'use strict';

// Reuse the exact customer-side eligibility and read-only checkout validators.
// Publish only the allow-listed public fields; never publish instructor, roster,
// holds, source IDs or customer information from selector or checkout responses.
const fs = require('node:fs/promises');
const path = require('node:path');
const resolver = require('../docs/assets/resolved-selector-availability.js');
const index = require('../docs/assets/live-class-index.js');
const directory = path.join(__dirname, '../docs/data');
const outfile = path.join(directory, 'public-scheduled-checkout.json');

// Retry transport failures only; the existing validator still owns every eligibility decision.
function probeWithRecovery(request) {
  return async (url, init) => {
    try { return await request(url, init); }
    catch (error) {
      if (!(error?.name === 'TimeoutError' || (error?.name === 'TypeError' && !init?.signal?.aborted)) || (init?.method ?? 'GET') !== 'GET') throw error;
      return request(url, {...init, signal: AbortSignal.timeout(6500)});
    }
  };
}

async function main() {
  const fromPublic = process.argv.includes('--from-public');
  const check = {...resolver};
  if (fromPublic) {
    check.fetchCurrentPublication = (url, options) => resolver.fetchCurrentPublication(url,
      {...options, request:(resource, init) => fetch(new URL(resource, 'https://www.910cpr.com'), init)});
  } else {
    check.fetchCurrentPublication = async url => {
      const data = JSON.parse(await fs.readFile(path.join(directory, path.basename(path.dirname(url)), path.basename(url)), 'utf8'));
      const generated = Date.parse(data.generatedAt);
      if (data.pageKey !== path.basename(url, '.json') || !Number.isFinite(generated) ||
          generated > Date.now() || Date.now() - generated >= 45*60*1000) throw Error('Invalid publication');
      return data;
    };
  }
  const data = fromPublic
    ? index.publicManifest(await index.load(check))
    : await index.canonicalManifest(JSON.parse(await fs.readFile(
        path.join(__dirname, '../data/runtime/canonical_scheduling_demand.json'), 'utf8'
      )), probeWithRecovery(fetch));
  if (process.argv.includes('--stdout')) {
    process.stdout.write(JSON.stringify(data, null, 2) + '\n');
  } else {
    const temporary = outfile + '.tmp';
    await fs.writeFile(temporary, JSON.stringify(data, null, 2) + '\n', 'utf8');
    await fs.rename(temporary, outfile);
    console.log('Published ' + data.classes.length + ' verified scheduled checkout classes (' + data.coverage + ').');
  }
}
module.exports = {probeWithRecovery};
if (require.main === module) main().catch(err => { console.error(err.message); process.exitCode = 1; });
