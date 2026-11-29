const test = require('node:test');
const assert = require('node:assert/strict');
const {visibleEvents, miles, regions, ageHours} = require('../site/filters.js');
const now = new Date('2026-11-29T07:17:00Z');
const source = {id: 'example', last_success: now.toISOString(), status: 'ok'};
const event = {source_id: 'example', title: 'Gathering', start: '2026-12-04', end: '2026-12-04',
  state: 'NY', tz: 'America/New_York', kind: 'local', coords: [40.71, -74.01], status: 'scheduled'};
const filter = (events, options = {}, sources = [source]) => visibleEvents(events, sources,
  {mode: 'near', state: 'NJ', center: [40.7, -74.03], now, ...options});

test('nearby includes an event across a state border', () => assert.equal(filter([event]).length, 1));
test('state view does not include the neighboring state', () => assert.equal(filter([event], {mode: 'state'}).length, 0));
test('region view includes neighboring states in the region', () => assert.equal(filter([event], {mode: 'region'}).length, 1));
test('nearby excludes a distant venue and an unlocated venue', () => {
  assert.equal(filter([dict(event, {coords: [34, -118]}), dict(event, {coords: null})]).length, 0);
});
test('no location produces no nearby results', () => assert.equal(filter([event], {center: null}).length, 0));
test('online listings do not need coordinates or a state', () => {
  const online = dict(event, {kind: 'online', state: '', coords: null});
  assert.equal(filter([online], {mode: 'online'}).length, 1);
  assert.equal(filter([online]).length, 0);
});
test('national view includes only national gatherings', () => {
  assert.equal(filter([event, dict(event, {kind: 'national'})], {mode: 'national'}).length, 1);
});
test('expired, cancelled and postponed events disappear', () => {
  assert.equal(filter([dict(event, {end: '2026-11-28'}), dict(event, {status: 'cancelled'}), dict(event, {status: 'postponed'})]).length, 0);
});
test('Friday requires expiry, fresh source and its own view', () => {
  const friday = dict(event, {kind: 'jummah', validUntil: '2026-12-04'});
  assert.equal(filter([friday]).length, 0);
  assert.equal(filter([friday], {mode: 'jummah'}).length, 1);
  assert.equal(filter([friday], {mode: 'jummah'}, [dict(source, {last_success: '2026-11-20T07:00:00Z'})]).length, 0);
  assert.equal(filter([dict(friday, {validUntil: '2026-11-28'})], {mode: 'jummah'}).length, 0);
});
test('expiry uses event timezone rather than UTC date', () => {
  const west = dict(event, {start: '2026-11-28', end: '2026-11-28', tz: 'America/Los_Angeles'});
  assert.equal(filter([west], {mode: 'all'}).length, 1);
});
test('coverage maps 50 states and DC and measures real distance', () => {
  assert.equal(Object.keys(regions).length, 51);
  assert(miles([40.7, -74.03], [40.71, -74.01]) < 2);
  assert.equal(ageHours({last_success: '2026-11-27T07:17:00Z'}, now), 48);
});
function dict(base, changes) {return {...base, ...changes};}
