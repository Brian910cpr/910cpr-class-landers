const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { BUCKETS, mount, filterDates } = require("../docs/assets/calendar-time-filters.js");

class Element {
  constructor(tag, doc) {
    Object.assign(this, {tag, doc, children: [], attr: {}, events: {}, value: "", classList: {add() {}, remove() {}}});
  }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attr[key] = value; }
  getAttribute(key) { return this.attr[key]; }
  addEventListener(key, callback) { this.events[key] = callback; }
  focus() {}
  click() { this.events.click(); }
  find(predicate) {
    return [ ...this.children.filter(predicate), ...this.children.flatMap(child => child.find ? child.find(predicate) : []) ];
  }
}

const doc = {createElement: tag => new Element(tag, doc), createTextNode: text => ({text})};
const cases = [
  {random: 0.05, image: "after-work", ranges: ["evening", "late-pm"], times: ["17:00", "21:00", "23:59"]},
  {random: 0.50, image: "morning", ranges: ["am"], times: ["06:00", "11:59"]},
  {random: 0.99, image: "overnight", ranges: ["early-am"], times: ["00:00", "05:59"]},
];
const allTimes = ["00:00", "05:59", "06:00", "11:59", "12:00", "16:59", "17:00", "21:00", "23:59"];
const dates = [{date: "2026-12-01", startTimes: allTimes.map(startTime => ({startTime, courses: [{courseId: 42}]}))}];

for (const {random, image, ranges, times} of cases) {
  test(`${image} artwork filters actual start times without changing course or activating on load`, t => {
    t.mock.method(Math, "random", () => random);
    const host = new Element("div", doc);
    Object.assign(host, {ownerDocument: doc, id: "test", dataset: {}});
    let changes = 0;
    const controller = mount(host, { today: () => "2026-11-30", onChange: () => changes++, showShiftPrompt: true });
    const [button, ...extras] = host.find(e => e.className === "calendar-shift-prompt");
    assert.deepEqual(extras, []);
    const [photo] = button.find(e => e.tag === "img");
    assert.equal(photo.alt, "");
    assert.equal(button.children[0].className, "calendar-shift-picture");
    assert.equal(button.children[1].className, "calendar-shift-copy");
    const quotes = button.find(e => e.className === "calendar-shift-quote").map(e => e.textContent);
    assert.equal(new Set(quotes).size, 3);
    assert.ok(quotes.every(q => q.startsWith("“") && q.endsWith("”")));
    assert.match(button.getAttribute("aria-label"), /^Show .+ classes$/);
    assert.ok(fs.statSync("docs" + photo.src).size < 4096);
    assert.match(photo.src, new RegExp(`/${image}\\.webp$`));
    assert.equal(controller.constraints.active, false);
    assert.equal(changes, 0);

    button.click();
    assert.equal(changes, 1);
    assert.equal(button.getAttribute("aria-pressed"), "true");
    const boxes = host.find(e => e.type === "checkbox");
    assert.deepEqual(boxes.filter(e => e.checked).map(e => e.value), ranges);
    const actual = filterDates(dates, controller.constraints);
    assert.deepEqual(actual[0].startTimes.map(x => x.startTime), times);
    assert.ok(actual[0].startTimes.every(x => x.courses[0].courseId === 42));
    assert.deepEqual(filterDates([{...dates[0],startTimes:[]}], controller.constraints), []);

    button.click();
    assert.equal(controller.constraints.active, false);
    assert.equal(button.getAttribute("aria-pressed"), "false");
    assert.equal(changes, 2);
    assert.equal(host.find(e => e.className === "calendar-shift-prompt")[0], button);
  });
}
test("Mounts without opt-in keep existing controls and do not load artwork", () => {
  const host = new Element("div", doc);
  Object.assign(host, {ownerDocument: doc, dataset: {}});
  mount(host, { today: () => "2026-11-30", onChange: () => {} });
  assert.equal(host.find(e => e.className === "calendar-shift-prompt").length, 0);
  assert.equal(host.find(e => e.type === "checkbox").length, BUCKETS.length);
});

test('direct family #group link scrolls to a real alternate path without filtering or booking',()=>{
  let scrolls=0;
  const groupDoc={...doc,defaultView:{location:{pathname:'/bls',hash:'#group'},requestAnimationFrame:fn=>fn()},
    getElementById:()=>null,createElement:tag=>{
      const item=new Element(tag,groupDoc);item.scrollIntoView=()=>scrolls++;return item;
    }};
  const host=new Element('div',groupDoc);Object.assign(host,{ownerDocument:groupDoc,dataset:{}});
  const app=mount(host,{today:()=> '2026-11-30',onChange:()=>assert.fail('Group browsing must not change individual filters')});
  const group=host.find(el=>el.id==='group')[0];
  assert.equal(group.find(el=>el.tag==='a')[0].href,'/group-training.html?group=bls#request-form');
  assert.equal(scrolls,1);
  assert.equal(app.constraints.active,false);
});
