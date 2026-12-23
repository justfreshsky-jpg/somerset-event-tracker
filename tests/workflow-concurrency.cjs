'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const workflow=fs.readFileSync(new URL('../.github/workflows/pages.yml',`file://${__filename}`),'utf8');
const concurrency=workflow.split('\nconcurrency:\n')[1].split('\njobs:\n')[0];
const expression=concurrency.match(/group: public-calendar-\$\{\{ (.+) \}\}/)[1];
function group(event,stage,owner='workspace',ref='refs/heads/main',primary=false){
 return vm.runInNewContext(expression,{inputs:{primary_directory_only:primary},github:{event_name:event,ref,event:{client_payload:{claim:JSON.stringify({stage})}}},vars:{SCHEDULE_OWNER:owner},fromJSON:JSON.parse});
}
test('long expansion and inactive timers cannot occupy the publication queue',()=>{
 const publication=group('repository_dispatch','publication');
 assert.notEqual(group('repository_dispatch','directory'),publication);
 assert.notEqual(group('repository_dispatch','discovery'),publication);
 assert.notEqual(group('schedule'),publication);
 assert.notEqual(group('repository_dispatch','directory'),group('repository_dispatch','discovery'));
});
test('all actual publishers retain the same lock through receipt completion',()=>{
 const publication=group('repository_dispatch','publication');
 for(const event of ['push','workflow_dispatch'])assert.equal(group(event),publication);
 assert.equal(group('repository_dispatch','recovery'),publication);
 assert.equal(group('schedule',undefined,'github'),publication);
 // The lock is workflow-wide: releasing it before the receipt job could let
 // an older receipt overwrite the identity of a newer live deployment.
 assert.equal((workflow.match(/^concurrency:/gm)||[]).length,1);
 assert.ok(workflow.includes('\n  receipt:\n'));
 assert.match(concurrency,/cancel-in-progress: false/);
 assert.match(concurrency,/queue: max/);
});
test('PR verification cannot delay or replace production and remains isolated by ref',()=>{
 assert.notEqual(group('pull_request',undefined,'workspace','refs/pull/1/merge'),group('push'));
 assert.notEqual(group('pull_request',undefined,'workspace','refs/pull/1/merge'),group('pull_request',undefined,'workspace','refs/pull/2/merge'));
});

test('an owner primary-only review shares the directory lock, never the publisher',()=>{
 const recheck=group('workflow_dispatch',undefined,'workspace','refs/heads/main',true);
 assert.equal(recheck,group('repository_dispatch','directory'));
 assert.notEqual(recheck,group('repository_dispatch','publication'));
});
