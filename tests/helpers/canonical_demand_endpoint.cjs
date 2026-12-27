const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {stripTypeScriptTypes} = require('node:module');

function loadEndpoint(fetch) {
  const filename = path.resolve(__dirname, '../../supabase/functions/canonical-scheduling-demand/index.ts');
  const shared = fs.readFileSync(path.resolve(__dirname, '../../supabase/functions/_shared/external-roster-proof.ts'), 'utf8');
  const clock = fs.readFileSync(path.resolve(__dirname, '../../supabase/functions/_shared/scheduling-clock.ts'), 'utf8');
  const manual = fs.readFileSync(path.resolve(path.dirname(filename), 'manual-checkout-demand-proof.ts'), 'utf8');
  const source = (clock + '\n' + shared + '\n' + manual + '\n' + fs.readFileSync(filename, 'utf8').replace(/^(?:import|export \{).*;\r?\n/gm, '')).replace(/export /g, '');
  const context = vm.createContext({
    Date, Intl, URL, URLSearchParams, Request, Response, AbortSignal, console, fetch,
    Deno: {serve() {}, env: {get: name => ({SUPABASE_URL:'https://database.test', SUPABASE_SERVICE_ROLE_KEY:'fixture-only'})[name]}},
  });
  vm.runInContext(stripTypeScriptTypes(source) + '\nthis.api = {localDate, localMidnight, demandRange, projectDemand, loadDemand, handleRequest};', context, {filename});
  return context.api;
}

module.exports = {loadEndpoint};

if (require.main === module) {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const rows = Array.isArray(input) ? input : input.sessions;
  const health = Array.isArray(input) ? {sessions:[]} : input.health;
  const api = loadEndpoint(async url => {
    const request = new URL(url);
    if (request.pathname.includes('/admin/hot-sync')) return Response.json({});
    if (request.pathname.includes('/rpc/')) return Response.json(health);
    if (request.searchParams.get('registration_status') === 'eq.closed') return Response.json(rows);

    const offset = Number(request.searchParams.get('offset') || '0');
    const limit = Number(request.searchParams.get('limit') || rows.length);
    const page = rows.slice(offset, offset + limit);
    const range = page.length ? `${offset}-${offset + page.length - 1}/${rows.length}` : `*/${rows.length}`;
    return Response.json(page, {headers: {'content-range': range}});
  });
  api.handleRequest(new Request('https://endpoint.test/?from=2030-09-01&to=2030-10-01', {headers:{'x-hot-sync-admin-key':'fixture-only'}}))
    .then(response => response.text()).then(body => process.stdout.write(body));
}
