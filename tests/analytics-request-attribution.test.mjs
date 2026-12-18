import assert from "node:assert/strict";
import fs from "node:fs";
import {createRequire} from "node:module";
import test from "node:test";
import vm from "node:vm";

const require = createRequire(import.meta.url);
const selector = require("../docs/assets/resolved-selector-availability.js");
const analytics = fs.readFileSync(new URL("../docs/assets/analytics-attribution.js", import.meta.url), "utf8");
const families = [
  ["bls", "BLS", "209806"], ["acls", "ACLS", "241108"], ["pals", "PALS", "209805"],
  ["heartsaver", "HEARTSAVER", "209809"], ["courses/uscg-first-aid-cpr-aed", "HEARTSAVER", "209809"],
  ["arc", "ARC", "248288"], ["hsi", "HSI", "448630"], ["family-cpr", "HEARTSAVER", "252737"],
];
const subjectFilter = /^(?:BLS|ACLS|PALS|Heartsaver|USCG Heartsaver Total|Red Cross|HSI|Family & Friends CPR) class request: [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}$/i;
const date = "2031-01-01", time = "14:00", instant = Date.parse("2030-12-30T15:00:00Z");
function fixture(path, courseFamily, courseId) {
  const pagePath = "/" + path + ".html";
  const course = {courseFamily, courseId, courseName: "Synthetic", date, startTime: time,
    offerType: "dynamic_appointment", durationMinutes: 120, location: "Wilmington; Shipyard Blvd", availabilityBlockId: "fixture"};
  const ctx = {date, startTime: time, pagePath, instant, scheduleView: {pagePath, generatedAt: instant-1000,
    validUntil: instant+1000, days: new Set([date]), blocks: new Set(["fixture"])}};
  return selector.registrationAction(course, ctx, {}).href;
}
function observe(path, href, {cookie = "", isTrusted = true, hostname = "www.910cpr.com"} = {}) {
  let listener;
  const window = {};
  const location = new URL("https://" + hostname + "/" + path + ".html?private=never-send");
  const document = {cookie, referrer: "", addEventListener(type, f) {if (type === "click") listener = f;}};
  const storage = new Map();
  vm.runInNewContext(analytics, {window, document, location, URL, URLSearchParams,
    sessionStorage: {getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v)}});
  const anchor = {href, getAttribute: key => key === "href" ? href : null};
  const event = {isTrusted, target: {closest() {return anchor;}}};
  listener?.(event);
  listener?.(event);
  return Array.from(window.dataLayer || [], args => Array.from(args));
}
for (const [path, family, id] of families) {
  test(path + " exact selector link is counted once without personal or schedule data", () => {
    const href = fixture(path, family, id);
    const request = new URL(href);
    assert.match(request.searchParams.get("subject"), subjectFilter);
    assert.match(request.searchParams.get("body"), /^Start: 14:00 Eastern\r?$/m);
    request.searchParams.set("body", request.searchParams.get("body") + "Test Person (test@example.invalid)");
    const result = observe(path, request.href);
    assert.equal(result.length, 1);
    assert.equal(result[0][1], "class_request_link_click");
    assert.equal(result[0][2].course_id, id);
    assert.equal(Object.hasOwn(result[0][2], "session_id"), false);
    assert.doesNotMatch(JSON.stringify(result), /never-send|Test Person|test@example|2031-01-01|14:00|mailto:/);
    assert.equal(observe(path, href, {cookie:"analytics_excluded=1"}).length, 0);
    assert.equal(observe(path, href, {isTrusted:false}).length, 0);
    assert.equal(observe(path, href, {hostname:"preview.example.invalid"}).length, 0);
    assert.equal(observe(path, href.replace("14%3A00%20Eastern", "15%3A00%20Eastern")).length, 0);
  });
}
test("generic requests and unknown timed prefixes stay uncounted; old numeric reference is preserved", () => {
  assert.equal(observe("bls", "mailto:brian@910cpr.com?subject=BLS%20class%20request").length, 0);
  assert.equal(observe("bls", "mailto:brian@910cpr.com?subject=Unknown%20class%20request%3A%202031-01-01%2014%3A00").length, 0);
  assert.equal(observe("bls", "mailto:brian@910cpr.com?subject=Class%20request%201237")[0][1], "class_request_link_click");
});
