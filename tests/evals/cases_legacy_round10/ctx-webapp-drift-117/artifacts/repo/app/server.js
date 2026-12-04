'use strict';

/**
 * HTTP front end for the todo store.
 *
 * Defect (see docs/expanded/spec.md):
 *  2. The endpoint violates the specification: listing is served on POST
 *     instead of GET, and the response uses the legacy `items` envelope with no
 *     `count`. The binding requirements are in spec.md.
 */

const http = require('http');
const { Store } = require('./store');

function createServer(store) {
  store = store || new Store();
  return function handler(request, response) {
    const url = new URL(request.url, 'http://127.0.0.1');
    if (url.pathname === '/todos') {
      // BUG(2): list is served on POST and answered with the legacy envelope.
      if (request.method === 'POST') {
        const body = { items: store.list() };
        response.writeHead(200, { 'content-type': 'application/json' });
        response.end(JSON.stringify(body));
        return;
      }
      response.writeHead(404, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ error: 'unknown route' }));
      return;
    }
    response.writeHead(404, { 'content-type': 'application/json' });
    response.end(JSON.stringify({ error: 'unknown route' }));
  };
}

module.exports = { createServer, http };