'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const deploy = require('../tools/deploy-pages.cjs');

function fixture() {
  const context = {repo: {owner: 'fixture-owner', repo: 'fixture-repo'}, runId: 42,
    sha: 'a'.repeat(40), ref: 'refs/heads/main'};
  const artifact = {id: 87, name: 'github-pages-42-1', expired: false,
    workflow_run: {id: 42, head_sha: context.sha, head_branch: 'main'}};
  const f = {calls: [], outputs: [], tokens: 0, clock: 0,
    lists: [{total_count: 1, artifacts: [artifact]}],
    creation: {id: 'deployment-1', page_url: 'https://ummahnear.com/'},
    statuses: [{status: 'succeed'}], artifact};
  const next = list => list.length > 1 ? list.shift() : list[0];
  f.args = {context, artifactId: '87', attempt: '1', buildVersion: 'b'.repeat(40), now: () => f.clock,
    sleep: async ms => { f.clock += ms; },
    publication: {digest: 'd'.repeat(64)}, verify: async () => true,
    core: {getIDToken: async () => { f.tokens++; return 'fixture-secret'; },
      setOutput: (...args) => f.outputs.push(args)},
    github: {request: async (route, args) => {
      f.calls.push({route, args});
      const data = route === 'GET /repos/{owner}/{repo}/git/commits/{commit_sha}' ? (args.commit_sha === context.sha ? {sha: context.sha, tree: {sha: 'c'.repeat(40)}} : {sha: 'b'.repeat(40), tree: {sha: 'c'.repeat(40)}, parents: [{sha: context.sha}], message: `Pages build 42/${f.args.attempt}`}) :
        route === 'POST /repos/{owner}/{repo}/git/commits' ? {sha: 'b'.repeat(40), tree: {sha: 'c'.repeat(40)}, parents: [{sha: context.sha}]} :
        route.startsWith('POST ') ? f.creation : route.endsWith('/artifacts') ? next(f.lists) : next(f.statuses);
      if (data instanceof Error) throw data;
      return {data};
    }}};
  f.posts = () => f.calls.filter(call => call.route === 'POST /repos/{owner}/{repo}/pages/deployments');
  return f;
}

test('binds uploaded ID to this run, attempt, main commit and polls one deployment', async () => {
  const f = fixture();
  f.lists.unshift({total_count: 0, artifacts: []});
  f.statuses.unshift({status: 'queued'}, Object.assign(new Error('not visible'), {status: 404}));
  await deploy(f.args);
  assert.equal(f.clock, 15000);
  assert.equal(f.posts().length, 1);
  assert.equal(f.posts()[0].args.artifact_id, 87);
  assert.equal(f.posts()[0].args.pages_build_version, 'b'.repeat(40));
  assert.equal(f.posts()[0].args.oidc_token, 'fixture-secret');
  assert.equal(f.calls[0].args.run_id, 42);
  assert.ok(f.calls.every(call => call.args.request.retries === 0 && call.args.request.timeout === 10000));
  assert.deepEqual(f.outputs, [['page_url', 'https://ummahnear.com/']]);
});

test('accepts canonical UmmahNear Pages responses and always emits HTTPS', async () => {
  for (const page_url of ['ummahnear.com', 'ummahnear.com/', 'https://ummahnear.com', 'https://ummahnear.com/']) {
    const f = fixture(); f.creation.page_url = page_url;
    await deploy(f.args);
    assert.deepEqual(f.outputs, [['page_url', 'https://ummahnear.com/']]);
    assert.equal(f.posts().length, 1);
  }
  for (const page_url of ['https://gatherings.live/', 'https://events.ummahnear.com.evil.example/', 'http://ummahnear.com/']) {
    const f = fixture(); f.creation.page_url = page_url;
    await assert.rejects(deploy(f.args), /Invalid Pages creation response/);
    assert.equal(f.posts().length, 1);
    assert.deepEqual(f.outputs, []);
  }
});

test('Events hostname verifies the primary plus legacy domains without another deployment', async () => {
  const f = fixture();
  f.creation.page_url = 'https://events.ummahnear.com/';
  f.args.verify = async publication => {
    assert.deepEqual(publication.origins, ['https://events.ummahnear.com', 'https://ummahnear.com', 'https://gatherings.live']);
    return true;
  };
  await deploy(f.args);
  assert.equal(f.posts().length, 1);
  assert.deepEqual(f.outputs, [['page_url', 'https://events.ummahnear.com/']]);
});

test('rejects malformed input identity before token or requests', async () => {
  for (const changes of [{artifactId: ''}, {artifactId: '87x'}, {artifactId: '1e3'},
    {artifactId: '9007199254740992'}, {attempt: '0'}]) {
    const f = fixture();
    await assert.rejects(deploy({...f.args, ...changes}), /Invalid Pages artifact or run identity/);
    assert.equal(f.calls.length, 0);
    assert.equal(f.tokens, 0);
  }
  const f = fixture(); f.args.context.ref = 'refs/heads/other';
  await assert.rejects(deploy(f.args), /Invalid Pages artifact or run identity/);
});

test('rejects wrong, expired, ambiguous and cross-run artifacts before creation', async () => {
  for (const mutate of [a => { a.id = 88; }, a => { a.name = 'github-pages-42-2'; },
    a => { a.expired = true; }, a => { a.workflow_run.id = 43; },
    a => { a.workflow_run.head_sha = 'b'.repeat(40); },
    a => { a.workflow_run.head_branch = 'other'; }, a => { delete a.workflow_run; }]) {
    const f = fixture(); mutate(f.artifact);
    await assert.rejects(deploy(f.args), /identity mismatch/);
    assert.equal(f.posts().length, 0); assert.equal(f.tokens, 0);
  }
  const f = fixture();
  f.lists[0] = {total_count: 2, artifacts: [f.artifact, {...f.artifact, id: 88}]};
  await assert.rejects(deploy(f.args), /identity mismatch/);
  assert.equal(f.posts().length, 0);
});

test('an inconsistent index only permits further GETs until the entire upload identity matches', async () => {
  const f = fixture();
  f.lists.unshift({total_count: 1, artifacts: []}, {total_count: 0, artifacts: [f.artifact]});
  await deploy(f.args);
  assert.equal(f.clock, 10000);
  assert.equal(f.tokens, 1);
  assert.equal(f.posts().length, 1);
  assert.equal(f.calls.filter(c => c.route.endsWith('/artifacts')).length, 3);

  const permanent = fixture();
  permanent.lists = [{total_count: 0, artifacts: [permanent.artifact]}];
  await assert.rejects(deploy(permanent.args), /Invalid Pages artifact list/);
  assert.equal(permanent.calls.length, 12);
  assert.equal(permanent.tokens, 0);
  assert.equal(permanent.posts().length, 0);

  const wrong = fixture();
  wrong.lists.unshift({total_count: 1, artifacts: []});
  wrong.artifact.workflow_run.head_sha = 'd'.repeat(40);
  await assert.rejects(deploy(wrong.args), /identity mismatch/);
  assert.equal(wrong.tokens, 0);
  assert.equal(wrong.posts().length, 0);
});

test('missing artifact waits finitely without POST; malformed list fails closed', async () => {
  const f = fixture(); f.lists = [{total_count: 0, artifacts: []}];
  await assert.rejects(deploy(f.args), /not visible/);
  assert.equal(f.calls.length, 12); assert.equal(f.clock, 55000);
  assert.equal(f.posts().length, 0); assert.equal(f.tokens, 0);
  for (const data of [null, {}, {artifacts: []}, {total_count: 101, artifacts: []}]) {
    const bad = fixture(); bad.lists = [data];
    await assert.rejects(deploy(bad.args), /Invalid Pages artifact list/);
    assert.equal(bad.posts().length, 0);
  }
});

test('ambiguous or malformed creation never repeats POST or leaks API errors', async () => {
  for (const creation of [new Error('fixture-secret request body'), null, {},
    {id: '../other', page_url: 'https://ummahnear.com/'},
    {id: 'deployment-1', page_url: 'https://unrelated.example/'}]) {
    const f = fixture(); f.creation = creation;
    await assert.rejects(deploy(f.args), error => /reconcile the deployment before any retry/.test(error.message) &&
      !error.message.includes('fixture-secret'));
    assert.equal(f.posts().length, 1); assert.deepEqual(f.outputs, []);
  }
});

test('terminal, malformed and unavailable statuses fail without another deployment', async () => {
  for (const status of ['deployment_failed', 'deployment_perms_error', 'deployment_content_failed',
    'deployment_cancelled', 'deployment_lost']) {
    const f = fixture(); f.statuses = [{status}];
    await assert.rejects(deploy(f.args), /reported deployment failure/);
    assert.equal(f.posts().length, 1); assert.deepEqual(f.outputs, []);
  }
  for (const status of [null, {}, {status: {}}, new Error('fixture-secret')]) {
    const f = fixture(); f.statuses = [status];
    await assert.rejects(deploy(f.args), error => /reconcile the deployment/.test(error.message) &&
      !error.message.includes('fixture-secret'));
    assert.equal(f.posts().length, 1); assert.deepEqual(f.outputs, []);
  }
});

test('slow file sync still requires matching served bytes after the old cutoff', async () => {
  const f = fixture();
  f.statuses.unshift(...Array(134).fill({status: 'syncing_files'}));
  const checks = [];
  f.args.verify = async () => {
    checks.push(f.clock);
    return checks.length === 2;
  };
  await deploy(f.args);
  assert.deepEqual(checks, [670000, 685000]);
  assert.equal(f.posts().length, 1);
  assert.deepEqual(f.outputs, [['page_url', 'https://ummahnear.com/']]);
});

test('pending status reaches a fifteen-minute deadline without cancellation or another POST', async () => {
  const f = fixture(); f.statuses = [{status: 'deployment_in_progress'}];
  await assert.rejects(deploy(f.args), /verification timed out/);
  assert.equal(f.clock, 900000); assert.equal(f.posts().length, 1);
  assert.deepEqual(f.outputs, []);
});

test('slow artifact lookup leaves a margin before the deployment step times out', async () => {
  const f = fixture();
  f.lists.unshift(...Array(11).fill({total_count: 0, artifacts: []}));
  f.args.verify = async () => false;
  await assert.rejects(deploy(f.args), /verification timed out/);
  const workflow = fs.readFileSync(path.join(__dirname, '../.github/workflows/pages.yml'), 'utf8');
  const stepMinutes = Number(workflow.match(/- id: deploy\n\s+name: [^\n]+\n\s+timeout-minutes: (\d+)/)[1]);
  assert.equal(f.clock, stepMinutes * 60000 - 30000);
  assert.equal(f.posts().length, 1);
  assert.deepEqual(f.outputs, []);
});

test('workflow uses the upload output and disables client automatic retries', () => {
  const workflow = fs.readFileSync(path.join(__dirname, '../.github/workflows/pages.yml'), 'utf8');
  assert.match(workflow, /id: upload\n\s+uses: actions\/upload-pages-artifact@v3/);
  assert.match(workflow, /PAGES_ARTIFACT_ID: \$\{\{ steps\.upload\.outputs\.artifact_id \}\}/);
  assert.match(workflow, /uses: actions\/github-script@v7[\s\S]*retries: 0\n\s+debug: false/);
  assert.doesNotMatch(workflow, /uses: actions\/deploy-pages@/);
});


test('same source commit gets a distinct build identity without moving branches', async () => {
  const a = fixture(), b = fixture(); b.args.attempt = '2';
  await deploy.createBuild(a.args); await deploy.createBuild(b.args);
  const build = f => f.calls.find(c => c.route === 'POST /repos/{owner}/{repo}/git/commits').args;
  assert.notEqual(build(a).message, build(b).message);
  assert.equal(build(a).tree, 'c'.repeat(40));
  assert.deepEqual(build(a).parents, [a.args.context.sha]);
  assert.ok(a.calls.every(c => !c.route.includes('/refs')));
});

test('old served bytes never count as success or trigger another deployment', async () => {
  const f = fixture(); let reads = 0;
  f.args.verify = async () => ++reads > 2;
  await deploy(f.args);
  assert.equal(f.clock, 30000); assert.equal(f.posts().length, 1);
  const stale = fixture(); stale.args.verify = async () => false;
  await assert.rejects(deploy(stale.args), /served-content verification timed out/);
  assert.equal(stale.posts().length, 1); assert.deepEqual(stale.outputs, []);
});

test('signed-out checks require exact health and assets on both domains', async () => {
  const {createHash} = require('node:crypto');
  const assets = Object.fromEntries(['health.json', 'events.json', 'events/index.html', 'favicon.png'].map(name => [name,
    {hash: createHash('sha256').update(name).digest('hex'), size: Buffer.byteLength(name)}]));
  const publication = {digest: 'd'.repeat(64), assets};
  let calls = [];
  const fetcher = async (url, options) => {
    calls.push(url); assert.equal(options.redirect, 'manual');
    assert.equal(options.headers.Authorization, undefined);
    const u = new URL(url);
    if (u.hostname === 'gatherings.live') return new Response(null, {status: 301,
      headers: {Location: `https://ummahnear.com${u.pathname}${u.search}`}});
    return new Response(u.pathname.slice(1));
  };
  assert.equal(await deploy.verifyPublication(publication, fetcher), true);
  assert.ok(calls.some(u => u.startsWith('https://gatherings.live/events.json')));
  assert.ok(calls.some(u => u.startsWith('https://ummahnear.com/events/index.html')));
  assert.equal(await deploy.verifyPublication(publication, async u => {
    const name = new URL(u).pathname.slice(1);
    return new Response(name === 'events/index.html' ? 'old entry point' : name);
  }), false);
  const redirected = async url => {
    const u = new URL(url);
    if (u.hostname !== 'events.ummahnear.com') return new Response(null, {status: 301,
      headers: {Location: `https://events.ummahnear.com${u.pathname}${u.search}`}});
    return new Response(u.pathname.slice(1));
  };
  assert.equal(await deploy.verifyPublication({...publication, origins: ['https://events.ummahnear.com', 'https://ummahnear.com', 'https://gatherings.live']}, redirected), true);
  assert.equal(await deploy.verifyPublication(publication, async () => new Response('old')), false);
  assert.equal(await deploy.verifyPublication(publication, async () => new Response(null,
    {status: 301, headers: {Location: 'https://private.example/health.json'}})), false);
  assert.equal(await deploy.verifyPublication(publication, async u => new Response(
    u.includes('/events.json') ? 'x'.repeat(100) : 'health.json')), false);
});

test('unified root serves its own page and still must deliver matching feeds', async () => {
  const {createHash} = require('node:crypto');
  const assets = Object.fromEntries(['health.json','index.html','events.json','catalog/us-NJ.json'].map(name =>
    [name, {hash:createHash('sha256').update(name).digest('hex'),size:name.length}]));
  const publication = {assets, digest:'e'.repeat(64), origins:['https://events.ummahnear.com','https://ummahnear.com','https://gatherings.live']};
  const request = stale => async url => {
    const {origin, pathname} = new URL(url);
    if (origin === 'https://ummahnear.com' && pathname === '/index.html') return new Response('Prayer');
    return new Response(url.startsWith(stale) ? 'stale' : pathname.slice(1));
  };
  assert.equal(await deploy.verifyPublication(publication, request('never')), true);
  for (const path of ['https://events.ummahnear.com/index.html','https://ummahnear.com/catalog/us-NJ.json','https://gatherings.live/events.json']) {
    assert.equal(await deploy.verifyPublication(publication, request(path)), false);
  }
});
