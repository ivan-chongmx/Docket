// The online demo's part of the page. build.py puts it before the page's own script.
// It runs Docket's Python code in this tab, and every request to /api/ goes there and not to the network.
(() => {
  'use strict';
  const VERSION = '314.0.8', PYODIDE = `https://cdn.jsdelivr.net/pyodide/v${VERSION}/full/`;
  const network = window.fetch.bind(window), find = s => document.querySelector(s);

  find('#demo').innerHTML = `Online demo. The invoices are made up. Your changes stay in this browser tab until you reload. No AI is running.
    Photos aren't read. Each one adds the same made-up invoice.
    <a href="https://github.com/ivan-chongmx/Docket#results" target="_blank" rel="noopener" style="color:inherit">See how well the real AI reads invoices</a>.`;
  find('#demo').hidden = false;
  find('#sheet .empty').innerHTML = `<span role="status"><span class="spin" style="display:inline-block;vertical-align:-3px;margin-right:8px"></span>Loading the demo. This can take up to a minute, and the page may freeze for a few seconds.</span>`;
  // Nothing can work before Docket has started, so the buttons wait.
  const waiting = on => document.querySelectorAll('header .row,nav').forEach(e => { e.inert = on; e.style.opacity = on ? .4 : ''; });
  waiting(true);

  let python, runtimeFailed;
  const noRuntime = new Promise((_, failed) => { runtimeFailed = failed; });
  noRuntime.catch(() => {}); // it can fail before start() waits for it
  async function start() {
    const files = network('docket.zip', {cache: 'no-cache'}).then(r => { if (!r.ok) throw Error('docket.zip: ' + r.status); return r.arrayBuffer(); });
    files.catch(() => {}); // awaited below, after Pyodide
    await new Promise((done, failed) => {
      const s = document.createElement('script');
      s.src = PYODIDE + 'pyodide.js'; s.onload = done; s.onerror = () => failed(Error("Pyodide didn't load"));
      document.head.append(s);
    });
    python = await Promise.race([loadPyodide({indexURL: PYODIDE}), noRuntime]);
    await python.loadPackage(['micropip', 'pydantic', 'openai', 'anyio', 'httpx'], {messageCallback() {}});
    python.unpackArchive(await files, 'zip');
    // deps=False, because Pyodide's pydantic is older than the locked FastAPI asks for. Docket works with it.
    await python.runPythonAsync('import json, micropip\nawait micropip.install(json.load(open("wheels.json")), deps=False)');
    await python.runPythonAsync(python.FS.readFile('start.py', {encoding: 'utf8'}));
    return python.globals.get('handle');
  }
  const slow = setTimeout(() => { find('#sheet .empty').textContent = 'The demo is still loading. If nothing changes in the next minute, reload the page or try another browser.'; }, 90000);
  const ready = start().finally(() => clearTimeout(slow)).then(handle => { waiting(false); return handle; }, error => {
    console.error(error);
    find('#sheet .empty').innerHTML = `<span role="alert">The demo couldn't load. Check your internet connection, then reload the page.</span>`;
    return new Promise(() => {}); // requests wait for good, so the message above stays the only one
  });

  window.fetch = async (input, options) => {
    const request = new Request(input, options), url = new URL(request.url);
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) {
      const reply = network(input, options);
      // Pyodide 314.0.8 waits for good when this file fails to download, so watch it here.
      if (url.pathname.endsWith('.wasm')) reply.then(r => { if (!r.ok) throw Error('Pyodide: ' + r.status); return r.clone().arrayBuffer(); }).catch(runtimeFailed);
      return reply;
    }
    const handle = await ready;
    try {
      const body = new Uint8Array(await request.arrayBuffer()); // Request has encoded a form and set its content type
      const reply = await handle(request.method, url.pathname + url.search, request.headers.get('content-type') || '', body);
      const [status, headers, content] = reply.toJs();
      reply.destroy();
      return new Response(content, {status, headers});
    } catch (error) {
      console.error(error);
      return Response.json({detail: 'The demo stopped working. Reload the page to start again.'}, {status: 500});
    }
  };

  // Links and pictures don't go through fetch, so they get a blob address.
  async function link(path) {
    const r = await fetch(path);
    if (!r.ok) throw Error((await r.json()).detail);
    const blob = await r.blob();
    // A blob address belongs to this site, so one that held a web page could run its code here.
    if (!/^(image\/(jpeg|png|webp)|text\/csv)\b/.test(blob.type)) throw Error("That file isn't a photo.");
    return URL.createObjectURL(blob);
  }
  const links = [];
  find('#dlg').addEventListener('close', () => links.splice(0).forEach(URL.revokeObjectURL));
  find('#csv').addEventListener('click', async e => {
    e.preventDefault();
    const a = document.createElement('a');
    try { a.href = await link('/api/sheet.csv'); } catch (error) { return say(error.message); }
    a.download = 'docket.csv'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000); // some browsers start the download late
  });

  // The picture is drawn from the invoice demo mode returns, so it has today's date too.
  async function sample() {
    const v = JSON.parse(python.globals.get('sample')()), c = document.createElement('canvas'), p = c.getContext('2d');
    c.width = 900; c.height = 1000;
    const write = (text, x, y, size = 24, weight = '', align = 'left') => { p.font = `${weight} ${size}px Arial, sans-serif`; p.textAlign = align; p.fillText(text, x, y); };
    const row = (cells, y, weight) => cells.forEach((text, n) => write(text, [60, 540, 690, 840][n], y, 24, weight, n ? 'right' : 'left'));
    p.fillStyle = '#fff'; p.fillRect(0, 0, 900, 1000); p.fillStyle = '#111';
    write(v.supplier, 60, 110, 44, 'bold');
    write('Invoice ' + v.number, 60, 170); write('Date: ' + v.date.split('-').reverse().join('/'), 60, 208); write('Bill to: Sample Cafe', 60, 246);
    row(['Item', 'Qty', 'Unit price', 'Amount'], 340, 'bold'); p.fillRect(60, 356, 780, 2);
    v.line_items.forEach((i, n) => row([i.description, i.quantity, i.unit_price, i.amount], 400 + n * 50));
    p.fillRect(60, 430 + (v.line_items.length - 1) * 50, 780, 2);
    write('Total $' + v.total, 840, 490 + (v.line_items.length - 1) * 50, 32, 'bold', 'right');
    write('Made-up invoice for the Docket demo.', 60, 940, 20);
    const png = await (await network(c.toDataURL())).blob(); // Chrome can hold toBlob back until the next tap
    return new File([png], 'sample.png', {type: 'image/png'});
  }

  window.onlineDemo = {sample, link: async path => { const url = await link(path); links.push(url); return url; }};
})();
