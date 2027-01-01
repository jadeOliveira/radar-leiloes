"""Public national catalogues: scoped cards, original evidence and stable lot IDs."""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import Error as PlaywrightError

from .base import SiteAdapter, SourceUnavailable
from .public_listings import PublicListingsAdapter
from ..normalization import money


def normalize_location(text):
    return re.sub(r'\b(?:Balne[aá]rio\s+(?:de\s+)?)?Pi[cç]arras\s*(?:/|,|-)\s*SC\b',
                  'Balneário Piçarras/SC', text, flags=re.I)


def verify_fields(item, fields):
    for field in fields:
        item['field_verification'][field]='declared' if item.get(field) not in (None,[]) else 'unknown'


class NationalAdapter(PublicListingsAdapter):
    card_selector = '.card'

    def _read_cards(self, page):
        cards = page.locator(self.card_selector).evaluate_all(r'''(els, pattern) => els.flatMap(el => {
          const matcher=new RegExp(pattern,'i');
          const a = [...el.querySelectorAll('a[href]')].find(a=>matcher.test(new URL(a.href).pathname));
          const img=el.querySelector('img');
          const image=img && (img.dataset.src || img.currentSrc || img.src);
          return a ? [{href:a.href, text:el.innerText, image:image && !/logo|placeholder|noimage|sem-imagem/i.test(image) ? image : null}] : [];
        })''',self.config['path_pattern'])
        return list({c['href']:c for c in cards if self.host_matches(c['href']) and self.link_matches(c['href'])}.values())

    def listing_text(self, page):
        # Related lots and navigation never contribute identity or prices.
        return page.locator('body').evaluate(r'''el => {
          const c=el.cloneNode(true);
          c.querySelectorAll('header,footer,nav,script,style,.modal,.batch-number-nav,.disclaimer-legal,.cards,.related').forEach(n=>n.remove());
          return c.textContent.replace(/\s+/g,' ').trim();
        }''')

    def parse_listing(self, href, text, captured_at):
        text = normalize_location(text)
        for city in self.cities:
            text=re.sub(re.escape(city)+r'\s*(?:/|,|-)\s*Santa Catarina\b',city+'/SC',text,flags=re.I)
        item = super().parse_listing(href, text, captured_at)
        if not item:
            return None
        # Unknown area qualifiers and legal boilerplate remain unknown.
        registry = re.search(r'\bMatr(?:[ií]cula(?:\(s\))?|\.)\s*(?:n[º°o.]?\s*)?[:#]?\s*([\d.]+(?:\s*/\s*[\d.]+)*)', text, re.I)
        if registry:
            item['registry_number'] = registry[1].rstrip('. ')
        address = re.search(r'(?:Endere[cç]o|Localiza[cç][aã]o)\s*:?\s*((?:Rua|R\.|Avenida|Av\.|Rodovia|Estrada|Travessa)\b.{3,220}?)(?=\s+(?:Descri[cç][aã]o|Comitente|Leiloeiro|CEP|Matr[ií]cula|Vara|F[oó]rum)\b|$)',text,re.I)
        if address:
            item['address'] = address[1].strip()
        for field, label in [('area_privative_m2','privativa'),('area_built_m2','constru[ií]da'),('area_total_m2','total')]:
            match = re.search(r'([\d.,]+)\s*m[²2]\s+de\s+[aá]rea\s+'+label, text,re.I)
            if match:
                item[field] = money(match[1])
        for field in ('registry_number','address','area_privative_m2','area_built_m2','area_total_m2'):
            item['field_verification'][field] = 'declared' if item[field] is not None else 'unknown'
        if re.search(r'IM[ÓO]VEL DESOCUPADO|Padr[aã]o,\s*DESOCUPADO|Obs\.:\s*Desocupad[oa]',text,re.I):
            item['occupancy']='desocupado'
            item['risk_flags']=[f for f in item['risk_flags'] if f not in ('occupied','occupancy_unknown')]
        # A repeated labelled round without an amount must not duplicate its
        # already complete observation from the same original page/card.
        events={}
        for event in item['auction_events']:
            key=(event['date'],event.get('time'),event.get('stage'))
            if key not in events or event.get('minimum_bid_brl') is not None:
                events[key]=event
        item['auction_events']=list(events.values())
        item['provenance']['confirmation_level'] = 'original_public_page'
        item['provenance']['auctioneer_is_source_label'] = True
        return item


class GrupoVIPAdapter(NationalAdapter):
    card_selector = '#placeholder .card-anuncio'

    def prepare(self, page):
        if urlsplit(page.url).path == '/':
            page.locator('#Filtro_CategoriaId').select_option(label='Imóveis')
            page.locator('#Filtro_LocalEstadoId').select_option('SC')
            with page.expect_response(lambda r: '/pesquisa' in r.url and 'handler=pesquisar' in r.url,timeout=20000) as pending:
                page.locator('form[action="/pesquisa/index"]').evaluate('form=>form.submit()')
            self.check_response(pending.value)
        if '/pesquisa' not in urlsplit(page.url).path:
            return
        # Search uses its own public AJAX renderer, which can take several seconds.
        page.wait_for_function("""() => {const e=document.querySelector('#placeholder');
          return e && (e.querySelector('a[href*="/evento/anuncio/"]') || /nenhum|0 lotes/i.test(e.innerText));} """, timeout=15000)

    def _load_more(self, page):
        # Read every SC catalogue page before the base applies city filters.
        if '/pesquisa' not in urlsplit(page.url).path:
            return
        cards = {}
        signatures = set()
        self.catalogue_pages = 0
        while True:
            current = super()._read_cards(page)
            signature = tuple(sorted(c['href'] for c in current))
            if signature in signatures:
                raise SourceUnavailable('Paginação VIP repetida; catálogo incompleto.')
            signatures.add(signature)
            self.catalogue_pages += 1
            cards.update((c['href'],c) for c in current)
            next_link = page.locator('.pagination li:not(.disabled) a[aria-label="Next"][data-ajax-url]')
            if not next_link.count():
                break
            target = parse_qs(urlsplit(next_link.get_attribute('data-ajax-url')).query)['pageNumber'][0]
            try:
                with page.expect_response(lambda r: '/pesquisa' in r.url and 'handler=pesquisar' in r.url,timeout=20000) as pending:
                    next_link.click()
                self.check_response(pending.value)
                page.wait_for_function('(target) => document.querySelector("#placeholder .pagination .active")?.textContent.trim() === target',arg=target,timeout=15000)
            except (SourceUnavailable,PlaywrightError) as error:
                self.catalogue_error=str(error)
                break
        self.catalogue_cards = list(cards.values())

    def _read_cards(self, page):
        return getattr(self,'catalogue_cards',None) or super()._read_cards(page)

    def _next_page_url(self, page):
        return None  # All public pages were traversed in _load_more.

    def collect(self, page):
        items,result = super().collect(page)
        result['pages_read'] = getattr(self,'catalogue_pages',result['pages_read'])
        result['catalogue_listings_seen'] = len(getattr(self,'catalogue_cards',[]))
        return items,result

    def parse_listing(self, href, text, captured_at):
        # The official catalogue is evidence even when a detail is unavailable.
        # Card visit counters and percentages are not auction amounts.
        events=[]
        for stage,amount,date,clock in re.findall(r'([12])[ºª]\s*Leil[aã]o:\s*(?:\d+\s+)?R\$\s*([\d.,]+)\s*(?:-[\d.,]+%\s*)?(\d{2}/\d{2}/\d{4})(?:\s+(\d{1,2}:\d{2}))?',text,re.I):
            events.append({'stage':{'1':'first','2':'second'}[stage],'date':datetime.strptime(date,'%d/%m/%Y').date().isoformat(),'time':clock or None,'minimum_bid_brl':money(amount)})
        item = super().parse_listing(href,text,captured_at)
        if item:
            item['auction_events']=events
            for stage in ('first','second'):
                item[stage+'_minimum_bid_brl']=next((e['minimum_bid_brl'] for e in events if e['stage']==stage),None)
            item['current_minimum_bid_brl']=None
            item['appraisal_value_brl']=None
            item['discount_on_appraisal_percent']=None
            item['provenance']['confirmation_level']='original_public_catalogue'
            item['risk_flags'].append('catalogue_confirmation_only')
            title=re.search(r'\bLocal:\s*.+?\s*(?:/|-)\s*SC\s+(?:TERRENO|APARTAMENTO|CASA|GALP[ÃA]O)\s+(.+?)\s+(?:[12][ºª]\s*Leil[aã]o|Compre J[aá]|Leil[aã]o [ÚU]nico)',text,re.I)
            if title:
                item['title']=title[1].strip()
            # Use only each round's explicitly labelled value. No inferred appraisal.
            item['source_listing_price_brl']=item['first_minimum_bid_brl'] or item['current_minimum_bid_brl']
            verify_fields(item,('auction_events','first_minimum_bid_brl','second_minimum_bid_brl','current_minimum_bid_brl','appraisal_value_brl','source_listing_price_brl'))
        return item


class FreitasAdapter(NationalAdapter):
    card_selector = '.cardlote'

    def listing_id(self, href):
        query = {k.casefold():v for k,v in parse_qs(urlsplit(href).query).items()}
        auction = query.get('leilaoid',[''])[0]
        lot = query.get('lotenumero',[''])[0]
        return f'{auction}:{int(lot)}' if auction.isdigit() and lot.isdigit() else None

    def prepare(self, page):
        if urlsplit(page.url).path.casefold().endswith('/pesquisar'):
            page.wait_for_function("() => document.querySelector('.cardlote') || /Nenhum lote localizado|Não foram localizados (?:mais )?lotes/i.test(document.body.innerText)",timeout=15000)

    def _load_more(self, page):
        if not urlsplit(page.url).path.casefold().endswith('/pesquisar'):
            return
        self.catalogue_pages = 1
        while True:
            before = page.locator('.cardlote').count()
            if re.search(r'Nenhum lote localizado|N[aã]o foram localizados (?:mais )?lotes',page.locator('body').inner_text(),re.I):
                break
            try:
                with page.expect_response(lambda r: urlsplit(r.url).path.casefold() == '/leiloes/pesquisarlotes',timeout=15000) as pending:
                    page.evaluate('window.scrollTo(0, document.body.scrollHeight - 100)')
                    page.wait_for_timeout(100)
                    page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
                self.check_response(pending.value)
                page.wait_for_function("(n) => document.querySelectorAll('.cardlote').length > n || /Não foram localizados (?:mais )?lotes|Nenhum lote localizado/i.test(document.body.innerText)",arg=before,timeout=15000)
            except SourceUnavailable as error:
                self.catalogue_error=str(error)
                break
            except PlaywrightError:
                self.catalogue_error='Paginação Freitas não confirmou o fim dos resultados; anúncios já lidos preservados.'
                break
            if page.locator('.cardlote').count() == before:
                break
            self.catalogue_pages += 1

    def catalogue_complete(self, page, body):
        return True  # Infinite-scroll catalogue fully read by _load_more.

    def collect(self,page):
        items,result=super().collect(page)
        result['pages_read']=getattr(self,'catalogue_pages',result['pages_read']) if result['pages_read'] else 0
        return items,result

    def listing_text(self,page):
        return page.locator('body').inner_text().split('Praça da Liberdade, 130')[0]

    def parse_listing(self,href,text,captured_at):
        # Location of the auctioneer (São Paulo) is not the asset's location.
        item=super().parse_listing(href,text,captured_at)
        if not item:
            return None
        bid=re.search(r'(R\$\s*[\d.,]+)\s*Lance\s+(?:M[ií]nimo|Inicial)',text,re.I)
        item['current_minimum_bid_brl']=money(bid[1]) if bid else None
        item['source_listing_price_brl']=item['current_minimum_bid_brl']
        # Opening dates and projected closing times never become auction rounds.
        date=re.search(r'Data do Leil[aã]o\s*(\d{2}/\d{2}/\d{4})\s*Hor[aá]rio\s*(\d{1,2}:\d{2})',text,re.I)
        if date and not item['auction_events']:
            item['auction_events']=[{'date':datetime.strptime(date[1],'%d/%m/%Y').date().isoformat(),'time':date[2],'stage':'unknown','minimum_bid_brl':item['current_minimum_bid_brl']}]
        verify_fields(item,('current_minimum_bid_brl','source_listing_price_brl','auction_events'))
        return item


class MegaLeiloesAdapter(NationalAdapter):
    card_selector = '#w0 .card'

    def listing_id(self,href):
        match=re.search(r'-([xj]\d+)$',urlsplit(href).path,re.I)
        return match[1].upper() if match else None

    def _next_page_url(self,page):
        link=page.locator('li.next:not(.disabled) a[href][data-page]')
        if link.count():
            href=link.first.evaluate('a=>a.href')
            return href if self.host_matches(href) else None
        return super()._next_page_url(page)

    def catalogue_complete(self,page,body):
        match=re.search(r'P[aá]gina\s+(\d+)\s+de\s+(\d+)',body,re.I)
        return bool(match and int(match[1])>=int(match[2]))

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,text,captured_at)
        if not item:
            return None
        initial=re.search(r'Valor inicial\s*R\$\s*([\d.,]+)',text,re.I)
        if initial:
            item['current_minimum_bid_brl']=money(initial[1])
        # The source labels a single scheduled sale simply as Data, not 1ª praça.
        if not item['auction_events']:
            date=re.search(r'\bData:\s*(\d{2}/\d{2}/\d{4})\s*[aà]s\s*(\d{1,2}:\d{2})',text,re.I)
            if date:
                item['auction_events']=[{'date':datetime.strptime(date[1],'%d/%m/%Y').date().isoformat(),'time':date[2],'stage':'unknown','minimum_bid_brl':item['current_minimum_bid_brl']}]
        verify_fields(item,('current_minimum_bid_brl','auction_events'))
        return item
