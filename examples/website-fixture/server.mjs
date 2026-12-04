import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const html = (title, heading, content = '') => `<!doctype html><html><head><title>${title}</title></head><body><main><h1>${heading}</h1>${content}</main></body></html>`;

export function createWebsiteFixture() {
  return http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    res.setHeader('content-type', 'text/html; charset=utf-8');
    if (url.pathname === '/store') return res.end(html('Local Store', 'Local Store', '<nav><a href="/catalog">Catalog</a><a href="/search?q=notebook">Search</a><a href="/products/missing">Featured notebook</a><a href="/off-origin-redirect">External promotion</a></nav>'));
    if (url.pathname === '/catalog') return res.end(html('Catalog', 'Catalog', '<a href="/products/notebook">Notebook</a><a href="/products/missing">Legacy item</a>'));
    if (url.pathname === '/search') return res.end(html('Search results', `Search results for ${url.searchParams.get('q') || ''}`, '<ul><li>Notebook</li></ul>'));
    if (url.pathname === '/products/notebook') return res.end(html('Notebook', 'Notebook', '<p>Price: $12</p>'));
    if (url.pathname === '/products/missing') { res.statusCode = 404; return res.end(html('Not Found', 'Product not found')); }
    if (url.pathname === '/off-origin-redirect') { res.writeHead(302, { location: 'https://example.com/' }); return res.end(); }
    if (url.pathname === '/slow') return setTimeout(() => res.end(html('Slow', 'Slow page')), 1800);
    res.statusCode = 404; return res.end(html('Not Found', 'Not found'));
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  createWebsiteFixture().listen(Number(process.env.PORT || 8086), '127.0.0.1');
}
