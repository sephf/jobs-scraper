"""
empleo.cr

El listado viene completo en el HTML del servidor, así que se lee con
requests + BeautifulSoup (sin navegador: rápido y sin instalar Chromium).
Si algún día el sitio empieza a exigir JavaScript o bloquea la petición,
se usa Playwright como respaldo automático.
"""
import os
import time

import requests
from bs4 import BeautifulSoup

from .base import HEADERS, Fuente, normalize_url, short_hash


class EmpleoCR(Fuente):
    key = "empleo"
    source = "empleo_cr"
    label = "empleo.cr"
    region = "Costa Rica"
    # cabecera (categoría, lugar, salario) + detalles + descripción
    description_selectors = [".job-detail-header", ".job-detail-detail", ".job-detail-description"]

    # ordenado por más nuevas: así, al llegar a una página ya conocida,
    # todo lo de atrás también es viejo y se puede parar
    URL = (
        "https://empleo.cr/job-list/?filter-orderby=newest&paged={page}"
        "&filter-date-posted=30days&filter-salary-from=0&filter-salary-to=1000000"
    )

    def __init__(self):
        # 0 = todas las páginas
        self.max_pages = int(os.getenv("EMPLEO_MAX_PAGES", "0"))

    # ------------------------------------------------------------------ común
    def _crawl(self, get_page, known_urls) -> list[dict]:
        """Recorre las páginas. get_page(n) devuelve la lista de ofertas de la página n
        como dicts {titulo, categoria, link, fecha}."""
        results, prev_links = [], set()
        current = 1
        while not (self.max_pages and current > self.max_pages):
            jobs = get_page(current)
            links = {j["link"] for j in jobs if j.get("link")}
            if not links or links == prev_links:
                break  # vacía o el sitio repite la última página
            prev_links = links
            print(f"[empleo.cr] página {current}")

            new_on_page = 0
            for j in jobs:
                if not (j.get("link") and j.get("titulo")):
                    continue
                url = normalize_url(j["link"])
                new_on_page += url not in known_urls
                results.append(self.job(uid=short_hash(url), title=j["titulo"], url=url,
                                        date=j.get("fecha"), category=j.get("categoria")))

            if known_urls and new_on_page == 0:
                break  # todo lo de aquí para atrás ya lo teníamos
            current += 1
            time.sleep(0.5)
        return results

    @staticmethod
    def _parse(html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        jobs = []
        for job in soup.select(".item-job"):
            title = job.select_one(".job-title")
            link = job.select_one(".job-title a[href]")
            cat = job.select_one(".category-job")
            time_el = job.select_one("time")
            date_el = job.select_one(".job-date, .date")
            jobs.append({
                "titulo": title.get_text(" ", strip=True) if title else None,
                "categoria": cat.get_text(" ", strip=True) if cat else None,
                "link": link["href"] if link else None,
                "fecha": (time_el.get("datetime") if time_el else None)
                         or (date_el.get_text(strip=True) if date_el else None),
            })
        return jobs

    # ------------------------------------------------- 1) requests (principal)
    def _scrape_requests(self, known_urls) -> list[dict]:
        session = requests.Session()
        session.headers.update(HEADERS)

        cache: dict[int, list] = {}

        def get_page(n):
            if n not in cache:
                resp = session.get(self.URL.format(page=n), timeout=20)
                if resp.status_code == 404:
                    return []
                resp.raise_for_status()
                cache[n] = self._parse(resp.text)
            return cache[n]

        # si la página 1 no trae ofertas, el sitio probablemente cambió o bloqueó
        if not get_page(1):
            raise RuntimeError("la página 1 vino sin ofertas")
        return self._crawl(get_page, known_urls)

    # --------------------------------------------------- 2) Playwright (respaldo)
    def _scrape_playwright(self, known_urls) -> list[dict]:
        from playwright.sync_api import sync_playwright
        from playwright.sync_api import TimeoutError as PWTimeout

        with sync_playwright() as p:
            try:
                # Chrome ya instalado en el sistema (los runners de GitHub lo traen)
                browser = p.chromium.launch(headless=True, channel="chrome")
            except Exception:
                browser = p.chromium.launch(headless=True)  # Chromium de Playwright
            page = browser.new_page(user_agent=HEADERS["User-Agent"])

            def get_page(n):
                try:
                    page.goto(self.URL.format(page=n), wait_until="domcontentloaded", timeout=20000)
                    page.wait_for_selector(".item-job", timeout=8000)
                except PWTimeout:
                    return []
                return self._parse(page.content())

            try:
                return self._crawl(get_page, known_urls)
            finally:
                browser.close()

    def scrape(self, known_urls):
        try:
            return self._scrape_requests(known_urls)
        except Exception as exc:
            print(f"[empleo.cr] sin navegador falló ({exc.__class__.__name__}: {exc}); "
                  f"probando con Playwright")
            return self._scrape_playwright(known_urls)
