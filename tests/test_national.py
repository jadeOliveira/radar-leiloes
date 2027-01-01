import json
import unittest
from pathlib import Path
from unittest.mock import Mock
from playwright.sync_api import sync_playwright
from monitor.collectors import ADAPTERS
from monitor.collectors.base import SiteAdapter, SourceUnavailable
from monitor.collectors.base import retry_deadline
from datetime import datetime
from monitor.normalization import identity_keys
from monitor.run import identity_conflict, possible_duplicates

ROOT=Path(__file__).resolve().parents[1]
CONFIG=json.loads((ROOT/'config/monitor.json').read_text())
STAMP='2027-01-01T19:00:00-03:00'

def adapter(name):
    c=next(s for s in CONFIG['sources'] if s['id']==name)
    return ADAPTERS[c['adapter']](c,CONFIG['cities'],CONFIG['timezone'])

class NationalParsingTests(unittest.TestCase):
    def test_vip_round_values_do_not_turn_into_appraisal_or_current_bid(self):
        text=('ABERTO PARA LANCES Local: BALNEÁRIO PIÇARRAS - SC TERRENO TERRENO COM 288,00 M² - ITACOLOMI '
              '1º Leilão: 314 R$ 245.000,00 -32,00% 14/01/2027 10:00 '
              '2º Leilão: R$ 362.031,98 15/01/2027 Leilão em: 13 dia(s) 0 Lote 19 Extrajudicial 2 Leilões')
        p=adapter('grupo_vip').parse_listing('https://www.leilaovip.com.br/evento/anuncio/terreno-com-28800-m-itacolomi-26520',text,STAMP)
        self.assertEqual(p['city'],'Balneário Piçarras')
        self.assertEqual(p['source_listing_ids'],['26520'])
        self.assertEqual([e['minimum_bid_brl'] for e in p['auction_events']],[245000,362031.98])
        self.assertEqual(p['auction_events'][0]['time'],'10:00')
        self.assertIsNone(p['auction_events'][1]['time'])
        self.assertIsNone(p['appraisal_value_brl'])
        self.assertIsNone(p['current_minimum_bid_brl'])
        self.assertIsNone(p['area_privative_m2'])
        self.assertEqual(p['validation_status'],'verified')
        self.assertEqual(p['field_verification']['first_minimum_bid_brl'],'declared')

    def test_freitas_ignores_increment_opening_and_auctioneer_state(self):
        a=adapter('freitas');text=(ROOT/'tests/fixtures/freitas-detail.txt').read_text()
        p=a.parse_listing('https://www.freitasleiloeiro.com.br/Leiloes/LoteDetalhes?leilaoId=8260&loteNumero=17',text,STAMP)
        self.assertEqual(p['source_listing_ids'],['8260:17'])
        self.assertEqual(p['city'],'Rio do Sul')
        self.assertEqual(p['current_minimum_bid_brl'],262000)
        self.assertEqual(p['field_verification']['current_minimum_bid_brl'],'declared')
        self.assertEqual(p['registry_number'],'69.469')
        self.assertEqual([(e['date'],e['time']) for e in p['auction_events']],[('2027-01-18','12:00')])
        q=a.parse_listing('https://www.freitasleiloeiro.com.br/Leiloes/LoteDetalhes?leilaoId=8260&loteNumero=18',text,STAMP)
        self.assertNotEqual(p['id'],q['id'])

    def test_mega_keeps_exact_areas_registry_pair_and_extrajudicial(self):
        p=adapter('mega_leiloes').parse_listing('https://www.megaleiloes.com.br/imoveis/apartamentos/sc/joinville/apartamento-133-m2-x132856',(ROOT/'tests/fixtures/mega-detail.txt').read_text(),STAMP)
        self.assertEqual(p['source_listing_ids'],['X132856'])
        self.assertEqual(p['registry_number'],'16.150 / 16.151')
        self.assertEqual(p['area_privative_m2'],133.65)
        self.assertEqual(p['modality'],'extrajudicial')
        self.assertEqual(p['current_minimum_bid_brl'],720900)
        self.assertEqual(p['occupancy'],'desocupado')
        self.assertEqual(p['auction_events'][0]['stage'],'unknown')

    def test_identity_aliases_survive_mega_slug_changes_and_tracking(self):
        a={'id':'old','city':'Joinville','official_url':'https://www.megaleiloes.com.br/imoveis/old-x132856?utm_source=a'}
        b={'id':'new','city':'Joinville','official_url':'https://www.megaleiloes.com.br/imoveis/new-x132856'}
        self.assertTrue(set(identity_keys(a)) & set(identity_keys(b)))

    def test_shared_address_does_not_merge_different_apartments(self):
        a={'city':'Joinville','address':'Rua A 10 apartamento 101','registry_number':'123'}
        b={**a,'address':'Rua A 10 apartamento 102'}
        self.assertIsNotNone(identity_conflict(a,b))
        self.assertIsNotNone(identity_conflict(a,{**a,'registry_number':'456'}))

    def test_hasta_generic_titles_no_longer_share_an_id(self):
        a=adapter('hasta');text='Apartamento Joinville/SC R$ 100.000,00 Código Lote 1002'
        p=a.parse_listing('https://hasta.com.br/imovel/1-apartamento-no-1002',text,STAMP)
        q=a.parse_listing('https://hasta.com.br/imovel/2-apartamento-no-1002',text,STAMP)
        self.assertNotEqual(p['id'],q['id'])

    def test_possible_duplicate_is_held_instead_of_created_from_price_only(self):
        old={'city':'Joinville','property_type':'Apartamento','source_listing_price_brl':265000,'registry_number':'1'}
        candidate={'city':'Joinville','property_type':'Apartamento','source_listing_price_brl':265000}
        self.assertEqual(possible_duplicates(candidate,[old]),[old])
        self.assertEqual(possible_duplicates({**candidate,'registry_number':'2'},[old]),[])

    def test_429_stops_same_host_and_retains_retry_after(self):
        a=SiteAdapter({'id':'x'},[],'America/Sao_Paulo');response=Mock(status=429,headers={'retry-after':'120'},url='https://example.test/list')
        with self.assertRaises(SourceUnavailable):a.check_response(response)
        page=Mock()
        with self.assertRaises(SourceUnavailable):a._open(page,'https://example.test/other')
        page.goto.assert_not_called()
        self.assertEqual(a.retry_after,'120')

    def test_retry_after_accepts_delay_and_http_date(self):
        now=datetime.fromisoformat(STAMP)
        self.assertEqual(retry_deadline('120',now),'2027-01-01T19:02:00-03:00')
        self.assertEqual(retry_deadline('Fri, 01 Jan 2027 22:02:00 GMT',now),'2027-01-01T19:02:00-03:00')
        self.assertIsNone(retry_deadline('invalid',now))

class NationalDOMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime=sync_playwright().start();cls.browser=cls.runtime.chromium.launch()
    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.runtime.stop()
    def setUp(self):
        self.page=self.browser.new_page();self.addCleanup(self.page.close)
    def test_empty_delucca_is_success_not_unrecognized_format(self):
        a=adapter('delucca');self.page.set_content('<p>IMÓVEIS 0 itens</p>')
        self.assertTrue(a.empty_catalogue(self.page,self.page.inner_text('body')))
        self.assertFalse(a.empty_catalogue(self.page,'IMÓVEIS EM LEILÃO'))
    def test_mega_last_page_stops_without_requesting_duplicate_page(self):
        a=adapter('mega_leiloes')
        self.assertTrue(a.catalogue_complete(self.page,'Exibindo 1 - 16 de 16. Página 1 de 1.'))
        self.assertFalse(a.catalogue_complete(self.page,'Página 1 de 3.'))
    def test_mega_follows_real_next_page_instead_of_jump_to_last(self):
        self.page.set_content('<ul><li class="next"><a data-page="1" href="https://www.megaleiloes.com.br/imoveis/sc?pagina=2">&gt;</a></li><li class="last"><a data-page="2" href="https://www.megaleiloes.com.br/imoveis/sc?pagina=3">Fim</a></li></ul>')
        self.assertEqual(adapter('mega_leiloes')._next_page_url(self.page),'https://www.megaleiloes.com.br/imoveis/sc?pagina=2')
    def test_freitas_card_does_not_climb_into_neighbouring_lot(self):
        self.page.set_content('<div><div class="cardlote"><a href="https://www.freitasleiloeiro.com.br/Leiloes/LoteDetalhes?leilaoId=1&loteNumero=1"></a>Casa Joinville/SC</div><div class="cardlote"><a href="https://www.freitasleiloeiro.com.br/Leiloes/LoteDetalhes?leilaoId=1&loteNumero=2"></a>Terreno Itajaí/SC</div></div>')
        cards=adapter('freitas')._read_cards(self.page)
        self.assertEqual(len(cards),2)
        self.assertNotIn('Itajaí',cards[0]['text'])
    def test_freitas_ajax_429_preserves_scanned_cards_and_stops_host(self):
        html='''<body style="height:5000px"><div class="cardlote"><a href="https://www.freitasleiloeiro.com.br/Leiloes/LoteDetalhes?leilaoId=1&loteNumero=1">Casa Joinville/SC</a></div>
        <script>let sent=false;window.addEventListener('scroll',()=>{if(!sent){sent=true;fetch('/Leiloes/PesquisarLotes?page=2')}})</script></body>'''
        self.page.route('https://www.freitasleiloeiro.com.br/**',lambda route:route.fulfill(status=429,headers={'Retry-After':'120'},body='Too many requests') if '/PesquisarLotes' in route.request.url else route.fulfill(content_type='text/html',body=html))
        self.page.goto('https://www.freitasleiloeiro.com.br/Leiloes/Pesquisar')
        a=adapter('freitas');a._load_more(self.page)
        self.assertEqual(a.blocked_http_status,429)
        self.assertEqual(a.retry_after,'120')
        self.assertEqual(len(a._read_cards(self.page)),1)
        with self.assertRaises(SourceUnavailable):a._open(self.page,'https://www.freitasleiloeiro.com.br/another')
    def test_vip_favourite_and_share_links_do_not_hide_the_actual_lot(self):
        self.page.set_content('<div id="placeholder"><div class="card-anuncio"><a onclick="favourite()"></a><a href="https://twitter.com/share">Share</a><a href="https://www.leilaovip.com.br/evento/anuncio/terreno-itacolomi-26520">Terreno Balneário Piçarras/SC</a><img src="https://www.leilaovip.com.br/arquivos/produto-sem-imagem.png"></div></div>')
        cards=adapter('grupo_vip')._read_cards(self.page)
        self.assertEqual(len(cards),1)
        self.assertIn('26520',cards[0]['href'])
        self.assertIsNone(cards[0]['image'])
    def test_mega_detail_excludes_legal_boilerplate_and_other_lots(self):
        self.page.set_content('<h1>Casa Joinville/SC</h1><div class="batch-number-nav">Lote 100</div><div class="disclaimer-legal">leilões judiciais</div><p>Extrajudicial Valor inicial R$ 100.000,00</p><div class="cards">Apartamento São Paulo/SP R$ 10,00</div>')
        text=adapter('mega_leiloes').listing_text(self.page)
        self.assertNotIn('São Paulo',text)
        self.assertNotIn('judiciais',text)
        self.assertIn('Extrajudicial',text)
    def test_national_galleries_never_use_recommendation_photos(self):
        from monitor.images import extract_property_images
        self.page.set_content('<div id="carouselLote"><div class="carousel-item"><img src="https://photos.test/own.jpg"></div></div><img src="https://photos.test/other-property.jpg">')
        self.assertEqual(extract_property_images(self.page,'freitas'),['https://photos.test/own.jpg'])
        self.assertEqual(extract_property_images(self.page,'grupo_vip'),[])

if __name__=='__main__':unittest.main()

class RunSafetyTests(unittest.TestCase):
    def test_persisted_retry_after_defers_next_run_without_contacting_source(self):
        import tempfile
        from unittest.mock import MagicMock,patch
        import monitor.run as run
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'data';data.mkdir()
            source={'id':'limited','name':'Limited','adapter':'fake'}
            path=root/'config.json';path.write_text(json.dumps({'cities':['Balneário Piçarras'],'sources':[source]}))
            (data/'properties.json').write_text(json.dumps({'properties':[]}))
            (data/'last-run.json').write_text(json.dumps({'sources':[{'source_id':'limited','retry_not_before':'2099-01-01T00:00:00-03:00'}]}))
            factory=Mock(side_effect=AssertionError('A fonte em cooldown não deve ser consultada'))
            with patch.object(run,'DATA_DIR',data),patch.object(run,'CONFIG_PATH',path),patch.object(run,'sync_playwright',MagicMock()),patch.dict(run.ADAPTERS,{'fake':factory}):
                self.assertEqual(run.main(),1)
            factory.assert_not_called()
            report=json.loads((data/'last-run.json').read_text())
            self.assertTrue(report['sources'][0]['deferred'])

    def test_conflicting_refresh_and_unconfirmed_discovery_preserve_valid_base_and_history(self):
        import tempfile
        from unittest.mock import MagicMock,patch
        import monitor.run as run
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'data';data.mkdir()
            old={'id':'known','city':'Balneário Piçarras','state':'SC','property_type':'Terreno','registry_number':'123','source_ids':['original'],'image_urls':['https://photos.test/own.jpg']}
            properties={'properties':[old],'updated_at':STAMP}
            (data/'properties.json').write_text(json.dumps(properties))
            history={'events':[{'property_id':'known','changes':[]}]}
            (data/'history.json').write_text(json.dumps(history))
            sources=[{'id':'original','name':'Original','adapter':'fake'},{'id':'spy','name':'Discovery','adapter':'fake','discovery_only':True}]
            path=root/'config.json';path.write_text(json.dumps({'cities':['Balneário Piçarras'],'sources':sources}))
            class FakeAdapter:
                def __init__(self,source,cities,timezone):self.source=source
                def collect(self,page):
                    item={**old,'registry_number':'456'} if self.source['id']=='original' else {**old,'id':'candidate','registry_number':None,'source_ids':['spy']}
                    return [item],{'source_id':self.source['id'],'status':'success','pages_read':1,'error':None}
            with patch.object(run,'DATA_DIR',data),patch.object(run,'CONFIG_PATH',path),patch.object(run,'sync_playwright',MagicMock()),patch.dict(run.ADAPTERS,{'fake':FakeAdapter}):
                self.assertEqual(run.main(),0)
            self.assertEqual(json.loads((data/'properties.json').read_text()),properties)
            self.assertEqual(json.loads((data/'history.json').read_text()),history)
            report=json.loads((data/'last-run.json').read_text())
            self.assertEqual(report['counts']['new_listings'],0)
            self.assertEqual(len(report['identity_conflicts']),1)
            self.assertEqual(len(report['discovery_candidates']),1)
