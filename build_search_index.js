const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, 'archive');
const zulipDir = path.join(root, 'zulip_json');
const outFile = path.join(root, 'search_index.json');

function stripHtml(s) {
  return String(s).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function decodeName(name) {
  // convert filename-like encodings to readable text
  return name.replace(/\.20/g, ' ').replace(/-/g, ' ').replace(/\.(json|html)$/i, '');
}

function build() {
  const docs = [];
  let nextId = 1;

  // add root index from stream_index.json if present
  try {
    const streamIndexPath = path.join(zulipDir, 'stream_index.json');
    if (fs.existsSync(streamIndexPath)) {
      const si = JSON.parse(fs.readFileSync(streamIndexPath, 'utf8'));
      const streams = si.streams || {};
      const streamSummaries = Object.keys(streams).map(s => {
        const topics = streams[s].topic_data ? Object.keys(streams[s].topic_data).join(', ') : '';
        return `${s} (${topics})`;
      }).join('; ');

      docs.push({ id: nextId++, title: 'Zulip Chat Archive', content: `Streams: ${streamSummaries}`, url: '/index.html' });
    }
  } catch (e) {
    console.error('Failed reading stream_index.json', e);
  }

  // walk directories under zulip_json
  const entries = fs.readdirSync(zulipDir, { withFileTypes: true });
  for (const ent of entries) {
    if (!ent.isDirectory()) continue;
    const dirName = ent.name; // e.g., '2-sandbox'
    const streamDisplay = dirName.includes('-') ? dirName.split('-').slice(1).join('-') : dirName;
    const streamDisplayNice = streamDisplay.replace(/-/g, ' ');

    // collect topic names for stream index doc
    const topicFiles = fs.readdirSync(path.join(zulipDir, dirName)).filter(f => f.endsWith('.json'));
    const topicNames = topicFiles.map(f => decodeName(f.replace(/\.json$/, '.json')).replace(/\.json$/, ''))
      .map(n => n.replace(/\.20/g, ' ')).map(n => n.replace(/\.(json|html)$/, ''));

    docs.push({ id: nextId++, title: `${streamDisplayNice} — Stream index`, content: `Stream: ${streamDisplayNice}. Topics: ${topicNames.join(', ')}`, url: `/stream/${dirName}/index.html` });

    for (const file of topicFiles) {
      try {
        const fpath = path.join(zulipDir, dirName, file);
        const arr = JSON.parse(fs.readFileSync(fpath, 'utf8'));
        const contents = arr.map(m => stripHtml(m.content || '')).join(' ');
        const base = file.replace(/\.json$/, '');
        const topicNice = decodeName(base + '.html');
        const title = `${topicNice} · ${streamDisplayNice} · Zulip Chat Archive`;
        const url = `/stream/${dirName}/topic/${base}.html`;
        docs.push({ id: nextId++, title, content: contents, url });
      } catch (e) {
        console.error('Failed reading', file, e);
      }
    }
  }

  fs.writeFileSync(outFile, JSON.stringify(docs, null, 2), 'utf8');
  console.log('Wrote', outFile, 'with', docs.length, 'documents');
}

build();
