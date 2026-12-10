import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const html = (title, heading, content = '') => `<!doctype html><html lang="en"><head><title>${title}</title><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><main><h1>${heading}</h1>${content}</main></body></html>`;

const storeContent = `<nav aria-label="Primary"><a href="/catalog">Catalog</a><a href="/search?q=notebook">Search</a><a href="/products/missing">Featured notebook</a><a href="/off-origin-redirect">External promotion</a><a href="/help">Help</a></nav>
<form role="search" action="/search" method="get"><label for="q">Search products</label><input id="q" type="search" name="q"><button type="submit">Go</button></form>
<form method="post" action="/subscribe"><label for="email">Email</label><input id="email" type="email" name="email"><button type="submit">Subscribe</button></form>`;

// Client-side state changes on one URL: tabs and a disclosure (SPA-style transitions).
const helpContent = `<div role="tablist" aria-label="Help topics">
<button role="tab" id="tab-shipping" aria-selected="true" aria-controls="panel-shipping">Shipping</button>
<button role="tab" id="tab-returns" aria-selected="false" aria-controls="panel-returns">Returns</button></div>
<section role="tabpanel" id="panel-shipping" aria-labelledby="tab-shipping"><p>Orders ship in 2 days.</p></section>
<section role="tabpanel" id="panel-returns" aria-labelledby="tab-returns" hidden><p>Returns accepted for 30 days.</p></section>
<p><a href="/account">My account</a></p>
<button aria-expanded="false" aria-controls="faq-answer">Do you ship abroad?</button><div id="faq-answer" hidden><p>Not yet.</p></div>
<script>
document.querySelectorAll('[role=tab]').forEach(tab => tab.addEventListener('click', () => {
  document.querySelectorAll('[role=tab]').forEach(t => { t.setAttribute('aria-selected', String(t === tab)); document.getElementById(t.getAttribute('aria-controls')).hidden = t !== tab; });
}));
const faq = document.querySelector('[aria-expanded]');
faq.addEventListener('click', () => { const open = faq.getAttribute('aria-expanded') !== 'true'; faq.setAttribute('aria-expanded', String(open)); document.getElementById('faq-answer').hidden = !open; });
</script>`;

export function createWebsiteFixture() {
  let posts = 0;
  let variant = 'default'; // 'changed': visual change on /store and a server error on /catalog (regression fixture)
  return http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    res.setHeader('content-type', 'text/html; charset=utf-8');
    if (req.method === 'POST') { posts += 1; return res.end(html('Subscribed', 'Subscribed')); }
    if (url.pathname === '/__fixture/variant') { variant = url.searchParams.get('name') === 'changed' ? 'changed' : 'default'; res.setHeader('content-type', 'application/json'); return res.end(JSON.stringify({ variant })); }
    if (url.pathname === '/__fixture/posts') { res.setHeader('content-type', 'application/json'); return res.end(JSON.stringify({ posts })); }
    if (url.pathname === '/store') return res.end(html('Local Store', 'Local Store', (variant === 'changed' ? '<p style="background:#c00;color:#fff;padding:40px;font-size:32px">Flash sale banner</p>' : '') + storeContent));
    if (url.pathname === '/catalog' && variant === 'changed') { res.statusCode = 500; return res.end(html('Error', 'Server error')); }
    // Seeded: image without alt text (accessibility) and a console error.
    if (url.pathname === '/catalog') return res.end(html('Catalog', 'Catalog', '<a href="/products/notebook">Notebook</a><a href="/products/missing">Legacy item</a><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" width="40" height="40"><script>console.error("seeded console error")</script>'));
    if (url.pathname === '/search') return res.end(html('Search results', `Search results for ${(url.searchParams.get('q') || '').replace(/[<>&"]/g, '')}`, '<ul><li>Notebook</li></ul>'));
    // Seeded: fixed-width element overflows a phone-width viewport.
    if (url.pathname === '/products/notebook') return res.end(html('Notebook', 'Notebook', '<p>Price: $12</p><div style="width:1200px">Specifications table</div>'));
    if (url.pathname === '/help') return res.end(html('Help', 'Help', helpContent));
    if (url.pathname === '/account') { res.statusCode = 401; return res.end(html('Sign in required', 'Sign in required')); }
    if (url.pathname === '/products/missing') { res.statusCode = 404; return res.end(html('Not Found', 'Product not found')); }
    if (url.pathname === '/off-origin-redirect') { res.writeHead(302, { location: 'https://example.com/' }); return res.end(); }
    if (url.pathname === '/slow') return setTimeout(() => res.end(html('Slow', 'Slow page')), 1800);
    res.statusCode = 404; return res.end(html('Not Found', 'Not found'));
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  createWebsiteFixture().listen(Number(process.env.PORT || 8086), '127.0.0.1');
}
