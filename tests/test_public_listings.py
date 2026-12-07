import json
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
from monitor.collectors import ADAPTERS
from monitor.images import extract_property_images

CONFIG = json.loads((Path(__file__).resolve().parents[1] / 'config/monitor.json').read_text())


def adapter(source):
    config = next(s for s in CONFIG['sources'] if s['id'] == source)
    return ADAPTERS[config['adapter']](config, CONFIG['cities'], CONFIG['timezone'])


class PublicListingParsingTests(unittest.TestCase):
    def test_stable_id_ignores_countdown_and_description_changes(self):
        a = adapter('donizette')
        url = 'https://www.donizetteleiloes.com.br/eventos/leilao/test/lote/11464/apartamento'
        first = a.parse_listing(url, 'Apartamento Joinville/SC Lance Inicial R$ 220.000,00', '2026-12-02T08:00:00-03:00')
        second = a.parse_listing(url, 'Apartamento Joinville/SC Lance Inicial R$ 176.000,00 Endereço: outro texto', '2026-12-03T08:00:00-03:00')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(first['source_listing_ids'], ['11464'])
        self.assertIsNone(first['area_privative_m2'])

    def test_opening_dates_do_not_become_auction_rounds(self):
        a = adapter('donizette')
        text = ('Apartamento Joinville/SC 1ª Leilão Abertura 12/11/2026 14:00 Leilão 14/12/2026 15:00 '
                '1º Leilão 14/12/2026 15:00 R$ 220.000,00 2º Leilão 18/12/2026 15:00 R$ 176.000,00')
        item = a.parse_listing('https://www.donizetteleiloes.com.br/eventos/leilao/test/lote/11464/apto', text, '2026-12-02T08:00:00-03:00')
        self.assertEqual([e['date'] for e in item['auction_events']], ['2026-12-14','2026-12-18'])
        self.assertEqual(item['second_minimum_bid_brl'], 176000)


class PublicListingDOMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)

    def test_gallery_excludes_related_properties_and_sponsor_logos(self):
        self.page.set_content('''<div id="carouselImgsLoteGrande"><a rel="prettyPhoto[carouselItem]" href="https://photos.test/own.jpg"></a></div>
        <img src="https://photos.test/sponsor.jpg"><div class="related"><img src="https://photos.test/other-house.jpg"></div>''')
        self.assertEqual(extract_property_images(self.page,'diego_leiloes'), ['https://photos.test/own.jpg'])

    def test_donizette_uses_next_page_instead_of_jump_to_last(self):
        self.page.set_content('''<ul class="default-pagination"><li class="arrow-right"><a href="https://www.donizetteleiloes.com.br/buscador?page=2">→</a></li>
        <li class="arrow-right double-right"><a href="https://www.donizetteleiloes.com.br/buscador?page=6">»</a></li></ul>''')
        self.assertTrue(adapter('donizette')._next_page_url(self.page).endswith('page=2'))

    def test_cards_do_not_mix_cities_in_enclosing_grid(self):
        self.page.set_content('''<mat-card><div class="lot-list-item"><a href="https://www.centralsuldeleiloes.com.br/leilao/1/lote/2/casa">Casa Joinville/SC</a></div>
        <div class="lot-list-item"><a href="https://www.centralsuldeleiloes.com.br/leilao/1/lote/3/terreno">Terreno Itajaí/SC</a></div></mat-card>''')
        cards = adapter('central_sul')._read_cards(self.page)
        self.assertEqual(cards[0]['text'],'Casa Joinville/SC')
        self.assertEqual(cards[1]['text'],'Terreno Itajaí/SC')

    def test_comprei_reports_access_denied(self):
        from monitor.collectors.base import SourceUnavailable
        self.page.set_content('<p>Acesso negado. Por favor verifique o endereço.</p>')
        with self.assertRaisesRegex(SourceUnavailable,'bloqueio respeitado'):
            adapter('comprei').prepare(self.page)

class CoastalParsingTests(unittest.TestCase):
    def test_daux_picarras_alias_and_single_closing_date(self):
        a=adapter('daux')
        item=a.parse_listing('https://www.daux.com/leilao/lote/474',
            'Terreno e 3 quitinetes DIA E HORA DO ENCERRAMENTO: 02/02/2027 às 14:00 '
            'Lance Inicial: R$ 118.000,00 Aguardando abertura Bem: Terreno em Piçarras/SC',
            '2026-12-07T13:00:00-03:00')
        self.assertEqual(item['city'],'Balneário Piçarras')
        self.assertEqual(item['source_listing_ids'],['474'])
        self.assertEqual(item['current_minimum_bid_brl'],118000)
        self.assertEqual(item['auction_events'][0]['date'],'2027-02-02')
        self.assertIsNone(item['area_privative_m2'])

    def test_dynamic_lot_identity_ignores_round_and_heading(self):
        a=adapter('baldissera')
        href='https://www.baldisseraleiloes.com.br/pregao/abc/def'
        first=a.parse_listing(href,'Casa Balneário Piçarras - SC 1º Leilão 15/01/2027 14:00 R$ 292.576,84','2026-12-07T13:00:00-03:00')
        second=a.parse_listing(href,'Casa Balneário de Piçarras/SC 2º Leilão 29/01/2027 15:00 R$ 149.214,19','2026-12-08T13:00:00-03:00')
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(second['source_listing_ids'],['def'])

    def test_new_gallery_excludes_other_properties(self):
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.set_content('<app-pregao><div class="swiper-slide"><img src="https://photos.test/own.jpg"></div></app-pregao><img src="https://photos.test/other.jpg">')
            self.assertEqual(extract_property_images(page,'baldissera'),['https://photos.test/own.jpg'])
            browser.close()

    def test_withdrawn_property_is_not_active_due_to_future_round(self):
        a=adapter('damiani')
        item=a.parse_listing('https://www.damianileiloes.com.br/pregao/abc/def',
            'Terreno Balneário Camboriú/SC RETIRADO 1º Leilão: 10/12/2026 16:00 Valor leilão: R$ 100.000,00',
            '2026-12-07T13:00:00-03:00')
        self.assertEqual(item['status'],'suspended')

class NavegantesSourcesTests(unittest.TestCase):
    def test_je_two_rounds_keep_explicit_dates_prices_and_identity(self):
        a=adapter('je')
        text=('Casa Imóvel em Navegantes/SC Identificador JE: 42358 Avaliação: R$ 1217598,35 '
              'Primeiro lance JE: R$ 1217598,35 Segundo lance JE: R$ 608799,18 Lance Mínimo: R$ 608799,18 '
              'Aberto para lances 1º Leilão: 21/01/2027 - Encerramento a partir das 10:00 '
              '2º Leilão: 21/01/2027 - Encerramento a partir das 14:00')
        first=a.parse_listing('https://www.jeleiloes.com.br/ofertas/leilao/imoveis/casas/42358/42679/imovel',text,'2026-12-07T14:00:00-03:00')
        second=a.parse_listing('https://www.jeleiloes.com.br/oferta/leilao/imoveis/casas/2917/id-42358/imovel',text,'2026-12-08T14:00:00-03:00')
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(first['current_minimum_bid_brl'],608799.18)
        self.assertEqual([e['time'] for e in first['auction_events']],['10:00','14:00'])
        self.assertEqual(first['property_type'],'Casa')

    def test_navegantes_neighborhood_in_other_state_is_not_the_city(self):
        self.assertIsNone(adapter('capta').parse_listing('https://captaleiloes.com.br/imovel/rs/porto-alegre/apartamento-1',
            'Apartamento Porto Alegre/RS Bairro Navegantes R$ 100.000,00','2026-12-07T14:00:00-03:00'))

    def test_capta_keeps_unverified_until_confirmation_at_bank(self):
        p=adapter('capta').parse_listing('https://captaleiloes.com.br/imovel/sc/navegantes/apartamento-3083435',
            'Apartamento em Navegantes/SC 1ª Praça: 14/12/2026 10:00 R$ 884.000,00',
            '2026-12-07T14:00:00-03:00')
        self.assertEqual(p['validation_status'],'nao_verificado')
        self.assertIsNone(p['official_url'])

    def test_je_detail_does_not_include_unrelated_navigation(self):
        class Page:
            url='https://www.jeleiloes.com.br/oferta/leilao/imoveis/casas/2917/id-42358/imovel'
            def content(self):
                return '<script>var lote = {"aid":42358,"titulo":"Imóvel em Navegantes/SC","descricao":"Casa &amp; terreno","valorMinimo":"608799.18"}; var leilao = {"statusString":"Aberto para lances"};</script>'
            def locator(self,selector):return self
            def inner_text(self):return '1º Leilão: 21/01/2027 - Encerramento a partir das 10:00 VEÍCULOS MOTOCICLETA SUCATA'
        text=adapter('je').listing_text(Page())
        self.assertIn('Casa & terreno',text)
        self.assertNotIn('MOTOCICLETA',text)
        self.assertIn('R$ 608799,18',text)

    def test_je_photos_are_taken_only_from_the_lot_thumbnails(self):
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.set_content('<ul class="lote-thumbs"><li><a data-size="1920x1080" href="https://photos.test/own.jpg"></a></li></ul><a data-size="1920x1080" href="https://photos.test/other.jpg"></a>')
            self.assertEqual(extract_property_images(page,'je'),['https://photos.test/own.jpg'])
            browser.close()

class ExplicitRoundLabelTests(unittest.TestCase):
    def test_initial_bid_label_between_date_and_price(self):
        p=adapter('daniel_garcia').parse_listing('https://danielgarcialeiloes.com.br/item/81339/detalhes',
            'Terreno Itapema/SC Data 1º Leilão: 25/01/2027 15:15 Lance Inicial: R$782.000,00 Data 2º Leilão: 01/02/2027 15:15 Lance Inicial: R$391.000,00',
            '2026-12-07T15:00:00-03:00')
        self.assertEqual([e['minimum_bid_brl'] for e in p['auction_events']],[782000,391000])
