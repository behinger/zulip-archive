// search.js - centralized search logic for index.html
// Requires: FlexSearch bundle loaded before this script, and
// elements with ids `q` and `results` present in the DOM.

// Enable debug logs
const DEBUG = true;

async function initSearchInline() {
    try {
        const res = await fetch('/search_index.json');
        const docs = await res.json();

        const idx = new FlexSearch.Document({
            tokenize: 'forward',
            document: {
                id: 'id',
                index: ['title', 'content'],
                store: ['title', 'url']
            },
            debug: true
        });

        docs.forEach(d => idx.add(d));
        if (DEBUG) console.log('FlexSearch(inline): built index with', docs.length, 'documents');

        const q = document.getElementById('q');
        const results = document.getElementById('results');

        function render(items) {
            if (!items || items.length === 0) {
                results.innerHTML = '<p>No results</p>';
                return;
            }
            results.innerHTML = items.map(it => `
                <div class="search-item" style="margin-bottom:8px">
                    <a href="${it.url}" target="_top"><strong>${escapeHtml(it.title)}</strong></a>
                </div>
            `).join('');
            if (DEBUG) {
                const dbg = document.createElement('pre');
                dbg.style.fontSize = '12px';
                dbg.style.background = '#f7f7f7';
                dbg.style.padding = '8px';
                dbg.textContent = JSON.stringify(items, null, 2);
                results.appendChild(dbg);
            }
        }

        function escapeHtml(s) { return String(s).replace(/[&<>\"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" })[c]); }

        let timer = null;
        q.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(async () => {
                const term = q.value.trim();
                if (!term) { results.innerHTML = ''; return; }
                const rawTitle = await idx.search(term, { field: 'title', limit: 20 });
                const rawContent = await idx.search(term, { field: 'content', limit: 20 });
                if (DEBUG) console.log('FlexSearch raw results:', { rawTitle, rawContent });

                function normalize(raw) {
                    if (!raw) return { ids: [], docs: [] };
                    if (Array.isArray(raw) && raw.length > 0) {
                        const first = raw[0];
                        if (typeof first === 'number' || typeof first === 'string') {
                            return { ids: raw.map(String), docs: [] };
                        }
                        if (first && typeof first === 'object') {
                            if ('title' in first || 'url' in first) {
                                return { ids: [], docs: raw.map(r => ({ title: r.title, url: r.url })) };
                            }
                            if ('id' in first && Array.isArray(first.result)) {
                                return { ids: raw.flatMap(r => r.result.map(String)), docs: [] };
                            }
                            if ('result' in first && Array.isArray(first.result)) {
                                return { ids: raw.flatMap(r => r.result.map(String)), docs: [] };
                            }
                            if ('id' in first) {
                                return { ids: raw.map(r => String(r.id)), docs: [] };
                            }
                        }
                    }
                    return { ids: [], docs: [] };
                }

                const nTitle = normalize(rawTitle);
                const nContent = normalize(rawContent);
                const docsFromSearch = [].concat(nTitle.docs || [], nContent.docs || []);
                const combinedIds = Array.from(new Set([].concat(nTitle.ids || [], nContent.ids || [])));
                if (DEBUG) console.log('Normalized ids:', combinedIds, 'direct docs:', docsFromSearch);

                const docsById = new Map(docs.map(d => [String(d.id), d]));
                const outFromIds = combinedIds.map(id => docsById.get(String(id))).filter(Boolean).map(d => ({ title: d.title, url: d.url }));

                const all = [];
                const seen = new Set();
                for (const d of docsFromSearch.concat(outFromIds)) {
                    if (!d || !d.url) continue;
                    if (seen.has(d.url)) continue;
                    seen.add(d.url);
                    all.push(d);
                }
                if (DEBUG) console.log('Final result set:', all);

                render(all);
            }, 150);
        });

    } catch (e) {
        console.error('Search init failed', e);
        const sb = document.getElementById('searchbar');
        if (sb) sb.innerText = 'Search unavailable';
    }
}

// initialize when DOM is ready
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initSearchInline);
} else {
    initSearchInline();
}
