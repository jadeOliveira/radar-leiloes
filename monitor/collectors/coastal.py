"""Public coastal auction catalogues; lot identities and scoped galleries."""
import re
from .public_listings import PublicListingsAdapter
from .base import SourceUnavailable
from ..normalization import money, fold


class CoastalAdapter(PublicListingsAdapter):
    def _read_cards(self, page):
        # Read lot links only. Text from an enclosing auction can mix locations.
        return [{'href':u,'text':'','image':None} for u in dict.fromkeys(page.locator('a[href]').evaluate_all('es=>es.map(e=>e.href)')) if self.host_matches(u) and self.link_matches(u)]

    def parse_listing(self, href, text, captured_at):
        # All variants refer to the municipality, not the judicial comarca alone.
        text=re.sub(r'\b(?:Balne[aá]rio\s+(?:de\s+)?)?Pi[cç]arras\s*(?:/|,|-)\s*SC\b','Balneário Piçarras/SC',text,flags=re.I)
        text=re.sub(r'\b([A-Za-zÀ-ÿ ]+)\s*\(SC\)',r'\1/SC',text)
        item=super().parse_listing(href,text,captured_at)
        if item:
            # Match explicit labelled values only, never offers/buttons/countdowns.
            bid=re.search(r'(?:Lance Inicial|Lance M[ií]nimo|Valor leil[aã]o)\s*:?\s*R\$\s*([\d.,]+)',text,re.I)
            if bid:item['current_minimum_bid_brl']=money(bid[1])
        return item


class DauxAdapter(CoastalAdapter):
    def _read_cards(self, page):
        urls=page.locator('a[href]').evaluate_all('es=>es.map(e=>e.href)')
        auctions=list(dict.fromkeys(u for u in urls if self.host_matches(u) and re.search(r'/leilao/\d+$',u)))
        lots={u for u in urls if self.host_matches(u) and self.link_matches(u)}
        for url in auctions:
            self._open(page,url)
            lots.update(u for u in page.locator('a[href]').evaluate_all('es=>es.map(e=>e.href)') if self.host_matches(u) and self.link_matches(u))
        return [{'href':u,'text':'','image':None} for u in sorted(lots)]

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,text,captured_at)
        if item:
            m=re.search(r'DIA E HORA DO ENCERRAMENTO:\s*(\d{2}/\d{2}/\d{4})\s*[aà]s\s*(\d{2}:\d{2})',text,re.I)
            if m:
                from datetime import datetime
                item['auction_events']=[{'date':datetime.strptime(m[1],'%d/%m/%Y').date().isoformat(),'time':m[2],'stage':'single','minimum_bid_brl':item['current_minimum_bid_brl']}]
            if re.search('aguardando abertura',text,re.I):item['status']='scheduled_unverified'
        return item


class AstaveroAdapter(CoastalAdapter):
    def prepare(self,page):
        if not re.search(r'/pregao/',page.url):
            button=page.get_by_role('button',name='ABERTOS',exact=True)
            button.wait_for(timeout=12000);button.click();page.wait_for_timeout(1200)

    def _load_more(self,page):
        previous=-1
        while True:
            count=page.locator('mat-card[tabindex]').count()
            if count==previous:break
            previous=count;page.evaluate('window.scrollTo(0,document.body.scrollHeight)');page.wait_for_timeout(700)
        super()._load_more(page)

    def _read_cards(self,page):
        url=page.url
        cards=page.locator('mat-card[tabindex]').evaluate_all('es=>es.map((e,i)=>({index:i,text:e.innerText,visible:!!e.getClientRects().length}))')
        result=[];seen=set()
        for c in cards:
            if not c['visible'] or c['text'] in seen:continue
            seen.add(c['text'])
            # Catalogue has been fully read; only target municipalities need detail navigation.
            if not any(fold(city) in fold(c['text']) for city in self.cities):continue
            page.locator('mat-card[tabindex]').nth(c['index']).click();page.wait_for_url(re.compile('/pregao/'),timeout=10000)
            href=page.url
            if self.link_matches(href):result.append({'href':href,'text':c['text'],'image':None})
            self._open(page,url);self._load_more(page)
        return result

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,text,captured_at)
        if item:
            # The same registered property is published separately for each round.
            registry=re.search(r'Im[oó]vel\s+matr[ií]cula\s*(?:n[º°o.]*)?\s*([\d.]+)',text,re.I)
            if registry:
                item['registry_number']=registry[1].rstrip('.')
                item['field_verification']['registry_number']='declared'
            for event in item['auction_events']:
                stage={'first':'1','second':'2','third':'3'}.get(event['stage'])
                if stage:
                    match=re.search(stage+r'[º°ªo]?\s*Leil[aã]o:\s*\d{2}/\d{2}/\d{4}\s*\d{1,2}:\d{2}\s*Valor leil[aã]o:\s*R\$\s*([\d.,]+)',text,re.I)
                    if match:event['minimum_bid_brl']=money(match[1])
            for stage in ('first','second'):
                item[stage+'_minimum_bid_brl']=next((e['minimum_bid_brl'] for e in item['auction_events'] if e['stage']==stage and e['minimum_bid_brl'] is not None),None)
            displayed=re.search(r'\bValor:\s*R\$\s*([\d.,]+)',text,re.I)
            item['current_minimum_bid_brl']=item['second_minimum_bid_brl'] or item['first_minimum_bid_brl'] or (money(displayed[1]) if displayed else None)
            item['discount_on_appraisal_percent']=round((1-item['current_minimum_bid_brl']/item['appraisal_value_brl'])*100,2) if item['current_minimum_bid_brl'] and item['appraisal_value_brl'] else None
            # Portal availability overrides future dates and historical rounds.
            if re.search(r'\bRETIRADO\b',text,re.I):
                item['status']='suspended'
            elif re.search(r'\bABERTO\b',text,re.I):
                item['status']='active'
            if re.search(r'VENDA DIRETA',text.split('home')[0],re.I):
                closing=re.search(r'(\d{2}/\d{2}/\d{4})',text.split('home')[0])
                item['auction_events']=[]
                item['first_minimum_bid_brl']=None
                item['second_minimum_bid_brl']=None
                item['modality']='direct_sale'
                if closing:
                    from datetime import datetime
                    clock=re.search(r'Venda direta:\s*'+re.escape(closing[1])+r'\s*(\d{1,2}:\d{2})',text,re.I)
                    item['auction_events']=[{'date':datetime.strptime(closing[1],'%d/%m/%Y').date().isoformat(),'time':clock[1] if clock else None,'stage':'direct_sale','minimum_bid_brl':item['current_minimum_bid_brl']}]
        return item

    def listing_text(self,page):
        return page.locator('body').inner_text()


class JunkesAdapter(CoastalAdapter):
    pass


class DeLuccaAdapter(CoastalAdapter):
    def empty_catalogue(self, page, body):
        # A zero count next to the category is an explicit empty catalogue.
        return bool(re.search(r'IM[ÓO]VEIS\s+0\s+itens', body, re.I)) or super().empty_catalogue(page, body)
