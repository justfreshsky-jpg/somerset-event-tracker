# Legacy public links

`legacy-redirect.version.json` is a Firebase Hosting REST API version body for
redirecting public `gatherings.live` links to the same path on `ummahnear.com`.
It contains configuration only: no event copies, scripts, accounts or private data.
The existing GitHub Pages publisher remains the sole calendar publisher.

## Activation gates

This configuration is deployed on the dedicated `freshsky-public-links` Spark
project. Tests on its Google HTTPS address pass for all four paths below,
including exact query preservation. The project has no linked billing account.
Both legacy hostnames pass certificate-validated HTTPS tests directly at Google's
origin. Namecheap BasicDNS now has the Google hosting records, ownership proofs,
and free email forwarding. Public DNS propagation and independent email delivery
are still pending; Firebase currently reports a host mismatch against cached old
addresses. Keep Cloudflare's existing redirect until every check below passes.

1. Use the FreshSky owner and a dedicated Firebase **Spark** project with no
   billing account. Do not add Analytics, Gemini, databases, functions or timers.
   The owner explicitly approved the Firebase terms before project creation.
2. Publish this configuration through the Hosting REST API. Create a version,
   finalize that same version and release it once. No files need to be uploaded.
3. On its Google-provided HTTPS address, verify a 301 to UmmahNear for `/`,
   `/?lang=tr`, `/events.json?check=1` and `/catalog/us-NJ.json?check=1`.
   Require exact path and query preservation, valid TLS and identical final
   public-feed hashes. A browser-only JavaScript redirect is insufficient.
4. Add both old custom hostnames using **Advanced Setup**. Verify ownership and
   provision their certificates while the existing host still serves traffic.
   Test the new origin with the real hostnames and certificate validation before
   changing authoritative nameservers.
5. Restore Namecheap BasicDNS with Google's verified web records, the existing
   GitHub ownership TXT, and Namecheap Free Email Forwarding. Preserve the exact
   `corrections` alias to the verified FreshSky owner; do not add a catch-all.
   Keep the new domain's existing DNS and forwarding unchanged.
6. After propagation, repeat HTTPS, path/query and feed-hash checks through normal
   public DNS. Verify both correction aliases with owner-authorized delivery tests.
   Only then remove the unused Cloudflare zone, following its deletion gate.

Keep the old Cloudflare records available for rollback until these checks pass.
If Google provisioning, DNS, query preservation or delivery is unresolved, record
the specific gap and leave the working route in place. No NUI settings or data are
part of this procedure. No calendar schedule changes are required.

Spark avoids automatic usage charges, but its free hosting quota is finite:
Google may suspend serving after the free transfer allowance is exhausted. Never
link billing or upgrade automatically. This site serves only tiny redirects;
calendar assets continue to come directly from GitHub Pages.

References: [Hosting REST deployment](https://firebase.google.com/docs/hosting/api-deploy),
[custom-domain migration](https://firebase.google.com/docs/hosting/custom-domain),
and [free usage limits](https://firebase.google.com/docs/hosting/usage-quotas-pricing).
