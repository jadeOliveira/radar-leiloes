from .base import SiteAdapter, SourceUnavailable


class CompreiAdapter(SiteAdapter):
    def prepare(self, page):
        if 'acesso negado' in page.locator('body').inner_text(timeout=5000).casefold():
            raise SourceUnavailable('Acesso negado pela PGFN/Comprei; bloqueio respeitado.')
