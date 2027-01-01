"""Read the current listing's public gallery, including unloaded lazy images."""
from __future__ import annotations


def extract_property_images(page, source_id: str) -> list[str]:
    if source_id == 'grupo_vip':
        # Only catalogue thumbnails have been verified. Do not fall back to
        # arbitrary detail-page images while that gallery is inaccessible.
        return []
    scoped_galleries = {
        "freitas": "#carouselLote .carousel-item img",
        "mega_leiloes": ".owl-carousel .owl-item img",
        "leilao_brasil": "section.section-lote .gallery img, section.section-lote .slide-lote2 img",
        "je": ".lote-thumbs a[data-size]",
        "brasil_sul": '#carouselImgsLoteGrande a[rel^="prettyPhoto"]',
        "capta": ".splide__slide img",
        "baldissera": "app-pregao .swiper-slide img",
        "damiani": "app-pregao .swiper-slide img",
        "junkes": '#carouselImgsLoteGrande a[rel^="prettyPhoto"]',
        "daux": 'a[rel*=prettyPhoto], .flexslider .slides img',
        "delucca": 'a[href*="/media/cache/big/"]',
        "donizette": ".slide-lote2 img",
        "daniel_garcia": '#carouselImgsLoteGrande a[rel^="prettyPhoto"]',
        "diego_leiloes": '#carouselImgsLoteGrande a[rel^="prettyPhoto"]',
        "central_sul": ".gallery img",
    }
    if source_id in scoped_galleries:
        return page.locator(scoped_galleries[source_id]).evaluate_all(r"""els => [...new Set(els.map(el => el.href || el.dataset.src || el.currentSrc || el.src).filter(url => url && url.startsWith('https://') && !/logo|placeholder|noimage|default\.(?:png|jpg)|\.svg/i.test(url)))].slice(0,12)""")
    return page.evaluate(r"""(sourceId) => {
      // Hasta's recommendations are separate listings: never collect their photos.
      const images = sourceId === 'hasta'
        ? [...document.querySelectorAll('#galMain, .thumbs img')]
        : [...document.images].filter(image => !image.closest('header, footer, nav'));
      const urls = images.flatMap(image => {
        const srcset = image.getAttribute('srcset') || image.dataset.srcset || '';
        const candidates = [image.dataset.src, image.dataset.lazySrc, image.dataset.original,
          image.getAttribute('data-original-src'),
          ...srcset.split(',').map(part => part.trim().split(/\s+/)[0]),
          image.currentSrc, image.getAttribute('src')];
        if (sourceId !== 'hasta' && image.complete && image.naturalWidth > 0
            && (image.naturalWidth < 240 || image.naturalHeight < 150)) return [];
        return candidates.flatMap(source => {
          if (!source || /^(data:|blob:)/i.test(source)) return [];
          try {
            const url = new URL(source, location.href);
            if (!['http:', 'https:'].includes(url.protocol)) return [];
            if (/\.(svg|gif)(?:$|\?)/i.test(url.pathname)) return [];
            if (/logo|icon|avatar|banner|pixel|tracking|placeholder/i.test(url.pathname)) return [];
            return [url.href];
          } catch { return []; }
        });
      });
      return [...new Set(urls)].slice(0, 12);
    }""", source_id)
