"""Direct catalogues discovered while expanding Navegantes coverage."""
import html
import hashlib
import json
import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from .base import SiteAdapter
from .coastal import CoastalAdapter
from ..normalization import money


class JEAdapter(CoastalAdapter):
    def _read_cards(self, page):
        cards=SiteAdapter._read_cards(self,page)
        return list({c['href']:c for c in cards if self.host_matches(c['href'])}.values())

    def _next_page_url(self,page):
        if urlsplit(page.url).path=='/':
            return page.locator('a[href*="tipoPrincipal=Im"]').first.evaluate('a=>a.href')
        current=int(parse_qs(urlsplit(page.url).query).get('page',['1'])[0])
        links=page.locator('.pagination a[href]').evaluate_all('es=>es.map(e=>({href:e.href,text:e.textContent.trim()}))')
        return next((x['href'] for x in links if x['text']==str(current+1)),None)

    def listing_text(self,page):
        page_html=page.content();data={}
        for key in ('leilao','lote'):
            match=re.search(r'var '+key+r'\s*=\s*(\{)',page_html)
            if match:data[key]=json.JSONDecoder().raw_decode(page_html[match.start(1):])[0]
        lot=data.get('lote',{});auction=data.get('leilao',{})
        # Use the public lot payload also rendered in the visible price table.
        def br(value):return f'{float(value):.2f}'.replace('.',',')
        title=('Casa ' if '/casas/' in page.url else '')+lot.get('titulo','')
        labels=[]
        for key,label in [('valorAvaliacao','Avaliação'),('valorInicial','Primeiro lance JE'),('valorInicial2','Segundo lance JE'),('valorMinimo','Lance Mínimo')]:
            if lot.get(key) is not None:labels.append(f'{label}: R$ {br(lot[key])}')
        body=page.locator('body').inner_text()
        dates=re.findall(r'[12][º°ª]\s*Leil[aã]o:\s*\d{2}/\d{2}/\d{4}\s*-\s*Encerramento a partir das\s*\d{1,2}:\d{2}',body,re.I)
        description=html.unescape(re.sub('<[^>]+>',' ',lot.get('descricao','')))
        return f"{title} Identificador JE: {lot.get('aid','')} {' '.join(labels)} {auction.get('statusString','')} {' '.join(dates)} Descrição do lote: {description}"

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,text,captured_at)
        if not item:return None
        listing=re.search(r'Identificador JE:\s*(\d+)',text)
        if listing:
            item['source_listing_ids']=[listing[1]]
            item['id']=hashlib.sha256(f"source:{self.config['id']}:{listing[1]}".encode()).hexdigest()[:20]
        for stage,label in [('first','Primeiro'),('second','Segundo')]:
            m=re.search(label+r' lance JE:\s*R\$\s*([\d.,]+)',text)
            item[stage+'_minimum_bid_brl']=money(m[1]) if m else None
        events=[]
        for stage,date,clock in re.findall(r'([12])[º°ª]\s*Leil[aã]o:\s*(\d{2}/\d{2}/\d{4})\s*-\s*Encerramento a partir das\s*(\d{1,2}:\d{2})',text,re.I):
            stage={'1':'first','2':'second'}[stage]
            e={'stage':stage,'date':datetime.strptime(date,'%d/%m/%Y').date().isoformat(),'time':clock,'minimum_bid_brl':item[stage+'_minimum_bid_brl']}
            if e not in events:events.append(e)
        item['auction_events']=events
        if 'Aberto para lances' in text:item['status']='active'
        return item


class BrasilSulAdapter(CoastalAdapter):
    _read_cards=SiteAdapter._read_cards


class CaptaAdapter(CoastalAdapter):
    _read_cards=SiteAdapter._read_cards

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,text,captured_at)
        if item:
            # Broker publication is complementary evidence, not the bank's original.
            item['validation_status']='nao_verificado';item['official_url']=None
        return item
