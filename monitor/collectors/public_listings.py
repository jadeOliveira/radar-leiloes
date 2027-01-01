"""Direct public lot pages; stable source IDs and galleries scoped to the lot."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from .base import SiteAdapter
from ..normalization import money


class PublicListingsAdapter(SiteAdapter):
    def listing_id(self, href):
        match = re.search(self.config['listing_id_pattern'], urlsplit(href).path)
        return match.group(1) if match else None

    def _read_cards(self, page):
        # Read each lot container, rather than climbing from an empty image link
        # to an enclosing grid containing several unrelated properties.
        cards = page.evaluate(r"""({pattern}) => {
          const match = new RegExp(pattern, 'i');
          return [...document.querySelectorAll('a[href]')].filter(a => match.test(new URL(a.href).pathname)).map(a => {
            const card = a.closest('article.lote-main, .lote, .lot-list-item, app-lot-list-item');
            return {href:a.href, text:card?.innerText || a.innerText || '', image:null};
          });
        }""", {"pattern": self.config["path_pattern"]})
        unique = {}
        for card in cards:
            if self.host_matches(card['href']):
                parsed = urlsplit(card['href'])
                card['href'] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))
                previous = unique.get(card['href'])
                if not previous or len(card['text']) > len(previous['text']):
                    unique[card['href']] = card
        return list(unique.values())

    def parse_listing(self, href, text, captured_at):
        item = super().parse_listing(href, text, captured_at)
        if not item:
            return None
        # The canonical lot URL is stronger than generic headings and extracted
        # addresses. Do not create identities from navigation or auction numbers.
        listing_id = self.listing_id(href)
        if not listing_id:
            return None
        item['id'] = hashlib.sha256(f"source:{self.config['id']}:{listing_id}".encode()).hexdigest()[:20]
        item['source_listing_ids'] = [listing_id]
        # These fields need source-specific evidence; the generic parser can
        # mistake court names, navigation and total area for property metadata.
        for field in ('address', 'neighborhood', 'registry_number', 'registry_office',
                      'area_privative_m2', 'area_built_m2', 'area_total_m2', 'seller',
                      'payment_conditions', 'auction_lot'):
            item[field] = None
            item['field_verification'][field] = 'unknown'
        # Extract only consecutive labelled auction dates and prices. Opening
        # dates, countdowns and dates in legal descriptions are not auction rounds.
        events = []
        pattern = (r'([123])[º°ªo]?\s*(?:Leil[aã]o|Pra[cç]a)\s*:?\s*'
                   r'(?:dia\s*)?(\d{2}/\d{2}/\d{4})\s*(?:[aà]s\s*)?'
                   r'(\d{1,2}:\d{2})?(?:\s*h)?\s*(?:(?:Lance\s+(?:Inicial|M[ií]nimo)|Valor\s+leil[aã]o)\s*:?\s*)?(?:R\$\s*([\d.,]+))?')
        for stage, date, clock, amount in re.findall(pattern, text, re.I):
            try:
                date = datetime.strptime(date, '%d/%m/%Y').date().isoformat()
            except ValueError:
                continue
            event = {'date': date, 'time': clock or None,
                     'minimum_bid_brl': money(amount) if amount else None,
                     'stage': {'1': 'first', '2': 'second', '3': 'third'}[stage]}
            if event not in events:
                events.append(event)
        item['auction_events'] = events
        for stage in ('first', 'second'):
            item[f'{stage}_minimum_bid_brl'] = next((e['minimum_bid_brl'] for e in events if e['stage'] == stage and e['minimum_bid_brl'] is not None), None)
        # A generic labelled initial bid is safe; never infer the second round.
        bid = re.search(r'Lance\s+(?:Inicial|M[ií]nimo)\s*:?\s*R\$\s*([\d.,]+)', text, re.I)
        item['current_minimum_bid_brl'] = money(bid.group(1)) if bid else item['first_minimum_bid_brl']
        item['discount_on_appraisal_percent'] = round((1-item['current_minimum_bid_brl']/item['appraisal_value_brl'])*100,2) if item['current_minimum_bid_brl'] is not None and item['appraisal_value_brl'] else None
        item['classification'] = 'B'
        item['modality'] = 'extrajudicial' if re.search(r'extrajudicial|fiduci[aá]ria',text,re.I) else 'judicial' if re.search(r'\bjudicial\b',text,re.I) else None
        for field in ('auction_events','first_minimum_bid_brl','second_minimum_bid_brl','current_minimum_bid_brl'):
            item['field_verification'][field] = 'declared' if item[field] not in (None, []) else 'unknown'
        # Re-evaluate status with the scoped auction events.
        if item['status'] in ('scheduled_unverified','ended_unverified'):
            item['status'] = 'scheduled_unverified' if any(e['date'] >= captured_at[:10] for e in events) else 'ended_unverified' if events else 'unknown'
        return item

    def listing_text(self, page):
        selector = {'donizette': 'section.section-lote', 'central_sul': 'app-lot-details'}.get(self.config['id'], 'body')
        return page.locator(selector).evaluate(r"""el => {
          const clone = el.cloneNode(true);
          clone.querySelectorAll('header, footer, nav, script, style, .navbar, .modal, app-lot-navigation, app-lot-table').forEach(n => n.remove());
          return clone.textContent.replace(/\s+/g, ' ').trim();
        }""")



class DonizetteAdapter(PublicListingsAdapter):
    def _next_page_url(self, page):
        link = page.locator('.default-pagination .arrow-right:not(.double-right) a[href]')
        if link.count():
            return page.evaluate('href => new URL(href, location.href).href', link.first.get_attribute('href'))
        return None


class DanielGarciaAdapter(PublicListingsAdapter):
    pass


class CentralSulAdapter(PublicListingsAdapter):
    def _load_more(self, page):
        # The public Angular catalogue appends pages as the footer comes into view.
        previous = -1
        while True:
            count = len(self._read_cards(page))
            if count == previous:
                break
            previous = count
            page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
            page.wait_for_timeout(1500)
        super()._load_more(page)
