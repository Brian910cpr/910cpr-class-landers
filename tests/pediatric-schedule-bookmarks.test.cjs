const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {execFileSync} = require('node:child_process');
const {test} = require('node:test');
const path = require('node:path');
const vm = require('node:vm');
const ResolvedSelectorAvailability = require('../docs/assets/resolved-selector-availability.js');

const root = path.join(__dirname, '..');
const docs = path.join(root, 'docs');
const schedule = readFileSync(path.join(docs, 'schedule.html'), 'utf8');
const productionOrigin = 'https://www.910cpr.com';
const paths = [
  [
    "Pediatric in-person dates",
    "/heartsaver.html#pediatric-first-aid-cpr-aed-in-person",
    "351632",
    "in-person"
  ],
  [
    "Pediatric blended dates",
    "/heartsaver.html#pediatric-first-aid-cpr-aed",
    "251545",
    "blended"
  ]
];
const exact=Object.fromEntries(paths.map(([,url,id,delivery])=>[url,[id,delivery]]));
const decode = s => s.replaceAll('&amp;', '&').replaceAll('&quot;', '"');
const links = html => [...html.matchAll(/<a class="button" href="([^"]+)"(?: aria-label="([^"]+)")?>([^<]+)<\/a>/g)]
  .map(([, href, name, text]) => [decode(href), decode(name || text)]);

class Element {
  constructor() {
    this.classList = {add() {}, remove() {}};
    this.children = [];
    this.dataset = {};
    this.attrs = {};
  }

  set innerHTML(value) { this.children = []; this.content = value; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener() {}
  focus() {}
  scrollIntoView() {}
  append(...elements) { this.children.push(...elements); }
  appendChild(element) { this.append(element); }
  *descendants() {
    yield this;
    for (const child of this.children) yield* child.descendants();
  }
}

function initDestination(href, mobile = true) {
  const location = new URL(href, productionOrigin);
  const markup = readFileSync(path.join(docs, location.pathname), 'utf8');
  const script = [...markup.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1])
    .find(text => text.includes('const courseOptions ='));
  assert.ok(script, href);
  const elements = new Map();
  const listeners = new Map();
  // An absent optional element must be null, as it is in a real document.
  const markupIds = new Set([...markup.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '').matchAll(/\bid\s*=\s*["']([^"']+)["']/g)].map(match => match[1]));
  const getElementById = id => {
    if (!elements.has(id) && !markupIds.has(id)) return null;
    if (!elements.has(id)) {
      const node = new Element();
      node.parentNode = {insertBefore(child) { if (child.id) elements.set(child.id, child); }};
      elements.set(id, node);
    }
    return elements.get(id);
  };
  const pressed = () => [...getElementById('course-option-list').descendants()].filter(el => el.attrs['aria-pressed'] === 'true').map(el => el.dataset.courseId);
  const box = {
    URLSearchParams, ResolvedSelectorAvailability,
    CalendarTimeFilters: {mount: () => ({constraints: {}}), filterDates: dates => dates},
    window: {
      location,
      addEventListener: (event, callback) => listeners.set(event, callback),
      matchMedia: () => ({matches: mobile}),
      requestAnimationFrame() {},
    },
    document: {getElementById, createElement: () => new Element(), querySelector: () => null, addEventListener() {}},
    fetch: () => new Promise(() => {}), setInterval() {}, setTimeout() {},
  };
  vm.createContext(box);
  vm.runInContext(script, box, {filename: location.pathname});
  return {
    pressed,
    delivery: () => vm.runInContext('courseOptions.find(c => c.courseId === selectedCourseId).deliveryMode', box),
    projectedIds: () => {
      const slot = {courses: Object.values(exact).map(([courseId]) => ({courseId})).filter((item, i, all) => all.findIndex(row => row.courseId === item.courseId) === i)};
      box.fixture = slot;
      return Array.from(vm.runInContext('filteredCourses(fixture).map(c => c.courseId)', box));
    },
    switchBookmark: hash => { location.hash = hash; listeners.get('hashchange')(); },
  };
}


test('generated and committed Schedule both point to the two pediatric variants by fragment',()=>{
  const generated=execFileSync('python3',['-B','-c','from scripts.build_index_from_public import build_html; print(build_html([]))'],{cwd:root,encoding:'utf8'});
  for (const html of [schedule,generated]) {
    assert.deepEqual(links(html).filter(([, label])=>label.startsWith('Pediatric')).map(([href,label])=>[label,href]),paths.map(([label,url])=>[label,url]));
    assert.doesNotMatch(html,/program=Pediatric/i);
  }
});

test('actual Heartsaver selector opens and filters only the selected pediatric course',()=>{
  for(const mobile of [true,false]) for(const [,url,id,delivery] of paths) {
    const selector=initDestination(url,mobile);
    assert.deepEqual(selector.pressed(),[id]);
    assert.equal(selector.delivery(),delivery);
    assert.deepEqual(selector.projectedIds(),[id]);
  }
});

test('switching bookmarks from the default or another pediatric course never mixes the variants',()=>{
  const selector=initDestination('/heartsaver.html');
  for(const [,url,id,delivery] of paths.concat(paths.slice(0,1))) {
    selector.switchBookmark(new URL(url,productionOrigin).hash);
    assert.deepEqual(selector.pressed(),[id]);
    assert.equal(selector.delivery(),delivery);
    assert.deepEqual(selector.projectedIds(),[id]);
  }
});
