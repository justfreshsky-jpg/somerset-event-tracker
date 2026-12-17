'use strict';
const {readFileSync} = require('node:fs');
const {createHash} = require('node:crypto');
const PUBLIC_ORIGINS = ['https://ummahnear.com', 'https://events.ummahnear.com'];
const DELIVERY_MS = 15 * 60_000;
const POLL_MS = 5_000;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');

// Use the upload action's ID, avoiding deploy-pages' separate Twirp artifact index.
// POST and status contract: actions/deploy-pages/v4/src/internal/api-client.js.
module.exports = async function deployPages({github, core, context, artifactId, attempt, buildVersion,
  sleep = ms => new Promise(resolve => setTimeout(resolve, ms)), now = Date.now,
  publication = loadPublication(), verify = verifyPublication}) {
  // Reserve the last 30 seconds of the 16-minute step even if artifact lookup is slow.
  const stepDeadline = now() + 16 * 60_000 - 30_000;
  const id = Number(artifactId), runId = context.runId;
  if (!/^[1-9]\d*$/.test(String(artifactId)) || !Number.isSafeInteger(id) ||
      !/^[1-9]\d*$/.test(String(attempt)) || !Number.isSafeInteger(runId) || runId <= 0 ||
      !/^[a-f0-9]{40}$/.test(buildVersion ?? '') || !/^[a-f0-9]{40}$/.test(context.sha) || context.ref !== 'refs/heads/main') {
    throw new Error('Invalid Pages artifact or run identity; no deployment requested.');
  }
  const name = `github-pages-${runId}-${attempt}`, repo = context.repo;
  async function request(route, args, message, polling = false) {
    try {
      return (await github.request(route, {...repo, ...args,
        request: {timeout: 10000, retries: 0}})).data;
    } catch (error) {
      if (polling && [404, 429, 500, 502, 503, 504].includes(error.status)) return {status: 'unknown_status'};
      // API errors can contain the OIDC request body. Never log their raw contents.
      throw new Error(message);
    }
  }
  let artifact;
  for (let check = 0; check < 12; check++) {
    const data = await request('GET /repos/{owner}/{repo}/actions/runs/{run_id}/artifacts',
      {run_id: runId, per_page: 100}, 'Pages artifact lookup failed; no deployment requested.');
    if (!Array.isArray(data?.artifacts) || !Number.isSafeInteger(data.total_count) ||
        data.total_count !== data.artifacts.length || data.total_count > 100) {
      // A newly uploaded artifact may appear before the run index agrees.
      // Discard inconsistent reads. Never use them for identity or creation.
      if (check < 11 && !(data?.total_count > 100 || data?.artifacts?.length > 100)) {
        await sleep(5000);
        continue;
      }
      throw new Error('Invalid Pages artifact list; no deployment requested.');
    }
    const matches = data.artifacts.filter(a => a?.name === name || a?.id === id);
    if (matches.length) {
      artifact = matches[0];
      if (matches.length !== 1 || artifact.name !== name || artifact.id !== id ||
          artifact.expired !== false || artifact.workflow_run?.id !== runId ||
          artifact.workflow_run?.head_sha !== context.sha || artifact.workflow_run?.head_branch !== 'main') {
        throw new Error('Pages artifact identity mismatch; no deployment requested.');
      }
      break;
    }
    if (check < 11) await sleep(5000);
  }
  if (!artifact) throw new Error('Pages artifact is not visible; no deployment requested.');
  let token;
  try { token = await core.getIDToken(); }
  catch { throw new Error('Pages identity token unavailable; no deployment requested.'); }
  if (!token) throw new Error('Pages identity token unavailable; no deployment requested.');
  // The existing discovery job creates a unique metadata commit. Publication
  // stays read-only and verifies that it contains exactly this reviewed tree.
  const source = await request('GET /repos/{owner}/{repo}/git/commits/{commit_sha}',
    {commit_sha: context.sha}, 'Pages source identity lookup failed.');
  const build = await request('GET /repos/{owner}/{repo}/git/commits/{commit_sha}',
    {commit_sha: buildVersion}, 'Pages build identity lookup failed.');
  if (source?.sha !== context.sha || !/^[a-f0-9]{40}$/.test(source?.tree?.sha ?? '') ||
      build?.sha !== buildVersion || build.sha === context.sha ||
      build?.tree?.sha !== source.tree.sha || build?.parents?.length !== 1 ||
      build.parents[0].sha !== context.sha || build.message !== `Pages build ${runId}/${attempt}`) {
    throw new Error('Invalid Pages build identity; no deployment requested.');
  }
  // Exactly one creation request. An ambiguous result must be reconciled, never retried here.
  const deployment = await request('POST /repos/{owner}/{repo}/pages/deployments',
    {artifact_id: id, pages_build_version: build.sha, oidc_token: token},
    'Pages creation was not confirmed; reconcile the deployment before any retry.');
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(String(deployment?.id ?? '')) ||
      !PUBLIC_ORIGINS.flatMap(origin => [origin, origin + '/', origin.slice(8), origin.slice(8) + '/']).includes(deployment?.page_url)) {
    throw new Error('Invalid Pages creation response; reconcile the deployment before any retry.');
  }
  const primary = new URL(deployment.page_url.startsWith('https://') ? deployment.page_url : 'https://' + deployment.page_url).origin;
  publication = {...publication, origins: [...new Set([primary, 'https://ummahnear.com', 'https://gatherings.live'])]};
  // Pages sync and signed-out byte checks share one budget after the single POST.
  const deadline = Math.min(stepDeadline, now() + DELIVERY_MS);
  for (let check = 0; check < DELIVERY_MS / POLL_MS && now() < deadline; check++) {
    const result = await request('GET /repos/{owner}/{repo}/pages/deployments/{deployment_id}',
      {deployment_id: deployment.id}, 'Pages status unavailable; reconcile the deployment before any retry.', true);
    if (result?.status === 'succeed') {
      // API success alone is not delivery. Only read while waiting; never redeploy.
      const remaining = deadline - now();
      if (remaining <= 0) break;
      if (await verify(publication, undefined, Date.now() + Math.min(60000, remaining)) && now() < deadline) {
        core.setOutput('page_url', primary + '/');
        return;
      }
      await sleep(Math.max(0, Math.min(15000, deadline - now())));
      continue;
    }
    if (['deployment_failed', 'deployment_perms_error', 'deployment_content_failed',
      'deployment_cancelled', 'deployment_lost'].includes(result?.status)) {
      throw new Error('Pages reported deployment failure; inspect the deployment before any retry.');
    }
    if (typeof result?.status !== 'string' || !/^[a-z_]{1,64}$/.test(result.status)) {
      throw new Error('Invalid Pages status response; reconcile the deployment before any retry.');
    }
    await sleep(Math.max(0, Math.min(POLL_MS, deadline - now())));
  }
  throw new Error('Pages status or served-content verification timed out; reconcile the deployment before any retry.');
};


function loadPublication(site = 'site') {
  const raw = readFileSync(`${site}/health.json`), health = JSON.parse(raw);
  const required = ['index.html', 'app.js', 'filters.js', 'i18n.js', 'style.css', 'events.json'];
  const files = health.files;
  if (!files || !required.every(name => Object.hasOwn(files, name)) || Object.keys(files).length > 200) {
    throw new Error('Invalid publication manifest');
  }
  const assets = {'health.json': {hash: digest(raw), size: raw.length}};
  for (const [name, hash] of Object.entries(files)) {
    if (!(required.includes(name) || /^(?:catalog-index\.json|catalog\/us-[A-Z]{2}\.json|location\.js|location-data\.json)$/.test(name)) ||
        !/^[a-f0-9]{64}$/.test(hash)) throw new Error('Invalid publication asset');
    const bytes = readFileSync(`${site}/${name}`);
    if (bytes.length > 16_000_000 || digest(bytes) !== hash) throw new Error('Publication asset hash mismatch');
    assets[name] = {hash, size: bytes.length};
  }
  // Keep the existing receipt contract for private consumers. Verify the public
  // entry point and icons against the same uploaded artifact before success.
  for (const name of ['events/index.html', 'favicon.png', 'apple-touch-icon.png']) {
    const bytes = readFileSync(`${site}/${name}`);
    if (bytes.length > 1_000_000 || (name === 'events/index.html' && digest(bytes) !== assets['index.html'].hash)) {
      throw new Error('Events entry point or icon mismatch');
    }
    assets[name] = {hash: digest(bytes), size: bytes.length};
  }
  return {digest: digest(raw), assets};
}

async function verifyPublication(publication, fetcher = fetch, deadline = Date.now() + 60000) {
  async function matches(origin, name) {
    if (Date.now() >= deadline) return false;
    const expected = publication.assets[name], controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.min(8000, deadline - Date.now()));
    try {
      let url = `${origin}/${name}?revision=${publication.digest}`;
      for (let hops = 0; hops < 3; hops++) {
        const r = await fetcher(url, {redirect: 'manual', signal: controller.signal,
          headers: {'Cache-Control': 'no-cache'}});
        if ([301, 302, 303, 307, 308].includes(r.status)) {
          await r.body?.cancel();
          const next = new URL(r.headers.get('location'), url);
          if (!PUBLIC_ORIGINS.includes(next.origin) || next.pathname !== `/${name}` || next.username || next.password) return false;
          url = next.href;
          continue;
        }
        if (r.status !== 200) { await r.body?.cancel(); return false; }
        let size = 0;
        const hash = createHash('sha256');
        for await (const chunk of r.body) {
          size += chunk.length;
          if (size > expected.size) { controller.abort(); return false; }
          hash.update(chunk);
        }
        return size === expected.size && hash.digest('hex') === expected.hash;
      }
      return false;
    } catch { return false; }
    finally { clearTimeout(timer); }
  }
  for (const origin of publication.origins ?? ['https://ummahnear.com', 'https://gatherings.live']) {
    if (![...PUBLIC_ORIGINS, 'https://gatherings.live'].includes(origin)) return false;
    // Do not fetch every asset while the old receipt is still being served.
    if (!await matches(origin, 'health.json')) return false;
    // The unified root hosts its own UI. Its JSON compatibility URLs still
    // have to deliver the exact current catalog, index and state shards.
    const unifiedRoot = origin === 'https://ummahnear.com' &&
      publication.origins?.[0] === 'https://events.ummahnear.com';
    const names = Object.keys(publication.assets).filter(name =>
      name !== 'health.json' && (!unifiedRoot || name.endsWith('.json')));
    let cursor = 0, ok = true;
    await Promise.all(Array.from({length: Math.min(4, names.length)}, async () => {
      while (ok && cursor < names.length) if (!await matches(origin, names[cursor++])) ok = false;
    }));
    if (!ok) return false;
  }
  return true;
}
module.exports.loadPublication = loadPublication;
module.exports.verifyPublication = verifyPublication;


module.exports.createBuild = async function createBuild({github, core, context, attempt}) {
  if (context.ref !== 'refs/heads/main' || !/^[a-f0-9]{40}$/.test(context.sha) ||
      !Number.isSafeInteger(context.runId) || context.runId <= 0 || !/^[1-9]\d*$/.test(String(attempt))) {
    throw new Error('Invalid Pages build identity');
  }
  const options = {...context.repo, request: {timeout: 10000, retries: 0}};
  try {
    const {data: source} = await github.request('GET /repos/{owner}/{repo}/git/commits/{commit_sha}',
      {...options, commit_sha: context.sha});
    if (source.sha !== context.sha || !/^[a-f0-9]{40}$/.test(source?.tree?.sha ?? '')) throw new Error();
    const {data: build} = await github.request('POST /repos/{owner}/{repo}/git/commits',
      {...options, message: `Pages build ${context.runId}/${attempt}`, tree: source.tree.sha, parents: [context.sha]});
    if (!/^[a-f0-9]{40}$/.test(build?.sha ?? '') || build.sha === context.sha) throw new Error();
    core.setOutput('build', build.sha);
  } catch { throw new Error('Pages build identity was not confirmed; no deployment requested.'); }
};
