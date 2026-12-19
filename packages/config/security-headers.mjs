/*
 * The one builder of the security headers every SlotSense AI frontend sends (LLD 12.2, FE-03): a weaker
 * policy needs a visible change here, not in one app's configuration. HSTS is set by the HTTPS terminator
 * (CloudFront), because the laptop deployment serves plain HTTP (D-05).
 */

/** Name that joins `report-to` in the policy to the address in the Reporting-Endpoints header. */
const REPORT_GROUP = "csp";

/**
 * @typedef {object} PolicyOptions
 * @property {boolean} development React needs eval for its development error overlays; production never allows it.
 * @property {string} [nonce] Per-request random value. Without it, Next.js inlines its RSC payload scripts into
 *   prerendered pages, so script-src has to keep 'unsafe-inline'; with it every page must render per request.
 * @property {boolean} [blobImages] Allow blob: images, for previews of files the user picked.
 * @property {boolean} [upgradeInsecureRequests] Only for apps that are always served over HTTPS.
 * @property {string} [reportPath] Path on the app's own origin that takes violation reports. Send
 *   `reportingEndpoints` with it: newer browsers find the path there, older ones in `report-uri`.
 */

/**
 * @param {PolicyOptions} options
 * @returns {string} the value of the Content-Security-Policy header
 */
export function contentSecurityPolicy({
  development,
  nonce,
  blobImages = false,
  upgradeInsecureRequests = false,
  reportPath,
}) {
  const scripts = nonce ? `'self' 'nonce-${nonce}' 'strict-dynamic'` : "'self' 'unsafe-inline'";
  // A nonce makes browsers ignore 'unsafe-inline', which the development error overlay needs for its styles.
  const styles = nonce && !development ? `'self' 'nonce-${nonce}'` : "'self' 'unsafe-inline'";
  return [
    "default-src 'self'",
    `script-src ${scripts}${development ? " 'unsafe-eval'" : ""}`,
    `style-src ${styles}`,
    `img-src 'self'${blobImages ? " blob:" : ""} data:`,
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(upgradeInsecureRequests ? ["upgrade-insecure-requests"] : []),
    ...(reportPath ? [`report-uri ${reportPath}`, `report-to ${REPORT_GROUP}`] : []),
  ].join("; ");
}

/**
 * @param {string} reportPath the same path as in the policy
 * @returns {string} the value of the Reporting-Endpoints header
 */
export function reportingEndpoints(reportPath) {
  return `${REPORT_GROUP}="${reportPath}"`;
}

/**
 * Headers for `headers()` in next.config.ts.
 *
 * @param {object} options
 * @param {"no-referrer" | "strict-origin-when-cross-origin"} options.referrerPolicy
 * @param {string} [options.contentSecurityPolicy] Left out by apps whose proxy.ts sends a policy with a fresh nonce.
 * @returns {{ key: string; value: string }[]}
 */
export function securityHeaders({ referrerPolicy, contentSecurityPolicy: policy }) {
  return [
    ...(policy ? [{ key: "Content-Security-Policy", value: policy }] : []),
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "Referrer-Policy", value: referrerPolicy },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
    {
      key: "Permissions-Policy",
      value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
    },
  ];
}
