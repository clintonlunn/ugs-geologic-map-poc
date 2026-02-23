const http = require('http');
const https = require('https');

const PORT = 8767;
const TARGET = 'https://webmaps.geology.utah.gov';

// Prevent crashes from unhandled errors
process.on('uncaughtException', (err) => {
  console.error('Uncaught:', err.message);
});
process.on('unhandledRejection', (err) => {
  console.error('Unhandled rejection:', err);
});

const server = http.createServer((req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET');
  if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }

  const targetUrl = TARGET + req.url;
  const proxyReq = https.get(targetUrl, (proxyRes) => {
    res.writeHead(proxyRes.statusCode, {
      'Content-Type': proxyRes.headers['content-type'] || 'image/png',
      'Access-Control-Allow-Origin': '*',
    });
    proxyRes.pipe(res);
    proxyRes.on('error', (e) => {
      console.error('Upstream read error:', e.message);
      res.end();
    });
  });

  proxyReq.on('error', (e) => {
    console.error('Proxy request error:', e.message);
    if (!res.headersSent) {
      res.writeHead(502);
      res.end('Proxy error: ' + e.message);
    }
  });

  // Handle client disconnecting mid-request
  res.on('error', (e) => {
    console.error('Response error:', e.message);
    proxyReq.destroy();
  });

  req.on('error', (e) => {
    console.error('Request error:', e.message);
    proxyReq.destroy();
  });
});

server.on('error', (e) => {
  console.error('Server error:', e.message);
});

server.listen(PORT, () => console.log(`CORS proxy on :${PORT} → ${TARGET}`));
