'use strict';

// Use the upload action's ID, avoiding deploy-pages' separate Twirp artifact index.
// POST and status contract: actions/deploy-pages/v4/src/internal/api-client.js.
module.exports = async function deployPages({github, core, context, artifactId, attempt,
  sleep = ms => new Promise(resolve => setTimeout(resolve, ms)), now = Date.now}) {
  const id = Number(artifactId), runId = context.runId;
  if (!/^[1-9]\d*$/.test(String(artifactId)) || !Number.isSafeInteger(id) ||
      !/^[1-9]\d*$/.test(String(attempt)) || !Number.isSafeInteger(runId) || runId <= 0 ||
      !/^[a-f0-9]{40}$/.test(context.sha) || context.ref !== 'refs/heads/main') {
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
  // Exactly one creation request. An ambiguous result must be reconciled, never retried here.
  const deployment = await request('POST /repos/{owner}/{repo}/pages/deployments',
    {artifact_id: id, pages_build_version: context.sha, oidc_token: token},
    'Pages creation was not confirmed; reconcile the deployment before any retry.');
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(String(deployment?.id ?? '')) ||
      !['https://gatherings.live/', 'https://gatherings.live', 'gatherings.live', 'gatherings.live/'].includes(deployment?.page_url)) {
    throw new Error('Invalid Pages creation response; reconcile the deployment before any retry.');
  }
  const deadline = now() + 600000;
  for (let check = 0; check < 120 && now() < deadline; check++) {
    const result = await request('GET /repos/{owner}/{repo}/pages/deployments/{deployment_id}',
      {deployment_id: deployment.id}, 'Pages status unavailable; reconcile the deployment before any retry.', true);
    if (result?.status === 'succeed') {
      core.setOutput('page_url', 'https://gatherings.live/');
      return;
    }
    if (['deployment_failed', 'deployment_perms_error', 'deployment_content_failed',
      'deployment_cancelled', 'deployment_lost'].includes(result?.status)) {
      throw new Error('Pages reported deployment failure; inspect the deployment before any retry.');
    }
    if (typeof result?.status !== 'string' || !/^[a-z_]{1,64}$/.test(result.status)) {
      throw new Error('Invalid Pages status response; reconcile the deployment before any retry.');
    }
    await sleep(5000);
  }
  throw new Error('Pages status timed out; reconcile the deployment before any retry.');
};
