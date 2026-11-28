import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../docs/assets/analytics-attribution.js", import.meta.url), "utf8");

function run({ referrer = "", search = "", cookie = "", href = "https://coastalcprtraining.enrollware.com/enroll?id=12345" } = {}) {
  const listeners = {};
  const attributes = new Map([["href", href]]);
  const link = {
    dataset: {},
    get href() { return attributes.get("href"); },
    getAttribute(name) { return attributes.get(name) || null; },
    setAttribute(name, value) { attributes.set(name, value); }
  };
  const document = {
    cookie,
    referrer,
    documentElement: {},
    querySelectorAll() { return [link]; },
    addEventListener(name, handler) { listeners[name] = handler; }
  };
  const session = new Map();
  const context = {
    URL,
    URLSearchParams,
    document,
    location: { href: "https://www.910cpr.com/bls.html" + search, hostname: "www.910cpr.com", pathname: "/bls.html", search },
    sessionStorage: { getItem: key => session.get(key) || null, setItem: (key, value) => session.set(key, value) },
    MutationObserver: class { observe() {} },
    window: { dataLayer: [] }
  };
  vm.runInNewContext(source, context);
  return { attributes, context, link, listeners };
}

test("decorates Enrollware handoff with the real organic source", () => {
  const result = run({ referrer: "https://www.google.com/search?q=bls+wilmington" });
  const destination = new URL(result.attributes.get("href"));
  assert.equal(destination.searchParams.get("utm_source"), "google");
  assert.equal(destination.searchParams.get("utm_medium"), "organic");
  assert.equal(destination.searchParams.get("utm_campaign"), "910cpr_registration");
  assert.equal(destination.searchParams.get("utm_content"), "bls-html_id-12345");
});

test("preserves genuine ChatGPT referral attribution and emits registration", () => {
  const result = run({ referrer: "https://chatgpt.com/" });
  result.listeners.click({ target: { closest: () => result.link } });
  const event = result.context.window.dataLayer.at(-1);
  assert.equal(event.event, "begin_registration");
  assert.equal(event.acquisition_source, "chatgpt.com");
  assert.equal(event.acquisition_medium, "ai-assistant");
  assert.equal(event.session_id, "12345");
  assert.equal(result.link.dataset.attributionBeginRegistration, "1");
});

test("does not turn an apex-to-www visit into a 910cpr self-referral", () => {
  const result = run({ referrer: "https://910cpr.com/bls.html" });
  const destination = new URL(result.attributes.get("href"));
  assert.equal(destination.searchParams.get("utm_source"), "direct");
  assert.equal(destination.searchParams.get("utm_medium"), "none");
});

test("does nothing on an excluded work device", () => {
  const result = run({ cookie: "lw_analytics_excluded=1" });
  assert.equal(result.attributes.get("href"), "https://coastalcprtraining.enrollware.com/enroll?id=12345");
  assert.equal(result.listeners.click, undefined);
});

function requestLink(body,subject="Class request"){
  return "mailto:brian@910cpr.com?"+new URLSearchParams({subject,body});
}
function click(result, trusted=true){result.listeners.click({isTrusted:trusted,target:{closest:()=>result.link}});}
const requestBody="I would like to ask about this class.\n\nCourse: AHA HeartCode BLS\nCourse ID: 210549\nDate: 2026-12-01\nStart: 10:00\nLocation: Wilmington; Shipyard Blvd\nEmail: customer@example.com";

test("counts the exact dated request once per tab and never sends the mailto URL or body",()=>{
  const href=requestLink(requestBody), result=run({href});
  click(result,false);
  assert.equal(result.context.window.dataLayer.length,0);
  click(result);click(result);
  assert.equal(result.context.window.dataLayer.length,1);
  const [command,event,params]=[...result.context.window.dataLayer[0]];
  assert.equal(command,"event");assert.equal(event,"class_request_link_click");
  assert.deepEqual(JSON.parse(JSON.stringify(params)),{send_to:"G-45PBWBK7KR",page_location:"https://www.910cpr.com/bls.html",request_channel:"email_app",source_path:"/bls.html",course_id:"210549"});
  assert.equal(result.attributes.get("href"),href);
  result.attributes.set("href",requestLink(requestBody.replace("10:00","10:30")));
  click(result);
  assert.equal(result.context.window.dataLayer.length,2);
  assert.doesNotMatch(JSON.stringify(result.context.window.dataLayer),/brian@|customer@|Shipyard|2026-12-01|10:30/);
});
test("counts dated directory requests using the public session number; excludes normal emails",()=>{
  const result=run({href:requestLink("Course: AHA BLS","Class request 14996400")});
  click(result);
  assert.equal(result.context.window.dataLayer[0][2].session_id,"14996400");
  for(const href of ["mailto:brian@910cpr.com",requestLink(requestBody,"General question"),
    requestLink(requestBody).replace("brian@910cpr.com","someone@else.test"),requestLink("Course ID: ABC123")]){
    result.attributes.set("href",href);click(result);
  }
  assert.equal(result.context.window.dataLayer.length,1);
});
test("does not emit request analytics from a private page or an analytics-excluded device",()=>{
 const r=run({href:requestLink(requestBody)});
 r.context.location.pathname="/admin/private-contact";
 click(r);
 assert.equal(r.context.window.dataLayer.length,0);
 assert.equal(run({href:requestLink(requestBody),cookie:"analytics_excluded=1"}).listeners.click,undefined);
});
test("never sends preview traffic to the production request-click metric",()=>{
 const r=run({href:requestLink(requestBody)});
 r.context.location.hostname="910cpr-class-landers.pages.dev";
 click(r);
 assert.equal(r.context.window.dataLayer.length,0);
});
