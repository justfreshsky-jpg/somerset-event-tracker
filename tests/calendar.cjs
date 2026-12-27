const test = require('node:test');
const assert = require('node:assert/strict');
const calendar = require('../hosting/calendar.js');
const event = {id:'example',start:'2026-12-11',end:'2026-12-11',time:'7:00–8:30 PM',
  tz:'America/New_York',verified_at:'2026-12-09T10:00:00Z',expires_at:'2026-12-12T05:00:00Z',
  url:'https://example.org/schedule',status:'scheduled',organizer:'Organizer'};
const now = new Date('2026-12-10T14:00:00Z');
const entry = (patch, title='Friday event') => calendar({...event,...patch},title,'12 Main St, NJ',now);
test('exports one occurrence with venue time, escaped address, source and stable ID',()=>{
  const {data,dateOnly}=entry({});
  assert.equal(dateOnly,false);
  for(const value of ['DTSTART:20261212T000000Z','DTEND:20261212T013000Z','UID:example@ummahnear.com',
    'LOCATION:12 Main St\\, NJ','URL:https://example.org/schedule']) assert.ok(data.includes(value));
  assert.doesNotMatch(entry({time:'7:00 PM'}).data,/DTEND/);
});
test('save only the published dates for uncertain times and ambiguous clocks',()=>{
  for(const [start,time] of [['2026-11-01','1:30 AM'],['2026-03-08','2:30 AM'],['2026-12-11','After Isha']]){
    assert.equal(entry({start,end:start,time}).dateOnly,true);
  }
  assert.match(entry({end:'2026-12-13'}).data,/DTEND;VALUE=DATE:20261214/);
  assert.equal(entry({start:'2026-12-32'}),null);
  assert.equal(entry({status:'cancelled'}),null);
  assert.equal(entry({expires_at:now.toISOString()}),null);
});
test('multilingual text folds on UTF-8 boundaries and cannot inject calendar fields',()=>{
  const {data}=entry({},'نماز '.repeat(60)+'\r\nEND:VEVENT');
  assert.ok(data.split('\r\n').every(line=>Buffer.byteLength(line)<=75));
  assert.equal(data.split('\r\nEND:VEVENT\r\n').length,2);
  assert.match(data.replaceAll('\r\n ',''),/\\nEND:VEVENT/);
});
test('calendar editors receive actual instants and exclusive end dates',()=>{
 const timed=entry({}).draft;
 assert.equal(timed.start,Date.parse('2026-12-12T00:00:00Z'));
 assert.equal(timed.end,Date.parse('2026-12-12T01:30:00Z'));
 assert.equal(entry({time:'After Isha'}).draft.end,Date.parse('2026-12-12'));
 assert.equal(timed.allDay,false);
 assert.deepEqual(Object.keys(timed).sort(),['address','allDay','end','notes','start','title']);
});
