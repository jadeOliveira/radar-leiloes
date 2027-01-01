"""Complementary discovery. Unconfirmed candidates never become new feed records."""
import re
import time
from .hasta import HastaAdapter
from .national import NationalAdapter, normalize_location


class SpyAdapter(NationalAdapter):
    def _read_cards(self,page):
        cards=page.locator('a[href*="/leilao/"]').evaluate_all("es=>es.map(e=>({href:e.href,text:e.innerText,image:null}))")
        return list({c['href']:c for c in cards if self.host_matches(c['href']) and self.link_matches(c['href'])}.values())

    def collect(self,page):
        started=time.monotonic(); original=self.config; cities=list(self.cities)
        records={};results=[]
        try:
            for city in cities:
                self.cities=[city]
                self.config={**original,'url':original['url'].replace('{city_slug}',HastaAdapter.city_slug(city))}
                items,result=super().collect(page);results.append(result)
                records.update((p['id'],p) for p in items)
                if getattr(self,'_blocked_hosts',None):
                    break
        finally:
            self.config=original;self.cities=cities
        pages=sum(r['pages_read'] for r in results)
        errors=[r['error'] for r in results if r.get('error')]
        pending=cities[len(results):]
        if pending:errors.append('Cidades adiadas após bloqueio: '+', '.join(pending))
        return list(records.values()),{'source_id':original['id'],'name':original['name'],'status':'partial' if errors and pages else 'failed' if errors else 'success','pages_read':pages,'listings_found':len(records),'listings_by_city':{c:sum(p['city']==c for p in records.values()) for c in cities},'error':'; '.join(errors) or None,'duration_seconds':round(time.monotonic()-started,2),'pending_cities':pending,'blocked_http_status':getattr(self,'blocked_http_status',None),'retry_after':getattr(self,'retry_after',None),'retry_not_before':getattr(self,'retry_not_before',None)}

    def parse_listing(self,href,text,captured_at):
        item=super().parse_listing(href,normalize_location(text),captured_at)
        if item:
            item['validation_status']='nao_verificado';item['official_url']=None
            item['provenance']['confirmation_level']='discovery_only'
        return item


class LeilaoBrasilAdapter(NationalAdapter):
    def _read_cards(self,page):
        # Same platform as Donizette; match lot URLs, not auction event headings.
        from .public_listings import PublicListingsAdapter
        return PublicListingsAdapter._read_cards(self,page)

    def _next_page_url(self,page):
        from .public_listings import DonizetteAdapter
        return DonizetteAdapter._next_page_url(self,page)

    def listing_text(self,page):
        return page.locator('section.section-lote').inner_text()

    def parse_listing(self,href,text,captured_at):
        # Catalogues render state before city; normalize only configured cities.
        for city in self.cities:
            text=re.sub(r'\bSC\s*-\s*'+re.escape(city)+r'\b',city+'/SC',text,flags=re.I)
        item=super().parse_listing(href,text,captured_at)
        if item and re.search(r'multipropriedade|fra[cç][aã]o de tempo',text,re.I):
            item['risk_flags'].append('fractional_ownership')
            item['title']='Fração de multipropriedade — '+item['property_type']
            share=re.search(r'\bCota\s+(\d+/\d+)',text,re.I)
            item['ownership_fraction']=share[1] if share else None
            item['provenance']['requires_identity_review']=True
        return item
