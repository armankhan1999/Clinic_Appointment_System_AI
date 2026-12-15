/**
 * Next.js rewrite of one API prefix to the FastAPI process on this machine, so the browser only ever talks to
 * the app's own origin (FE-01, no CORS). In the cloud, CloudFront routes /api/* to the API before Next.js.
 *
 * @param {string} prefix for example "/api/v1"
 * @param {string} port value of API_PORT; refused unless it is a port number, so it can never change the host
 * @returns {{ source: string; destination: string }}
 */
export function localApiRewrite(prefix, port) {
  if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65_535) {
    throw new Error(`API_PORT must be a TCP port number (1-65535), got "${port}"`);
  }
  return { source: `${prefix}/:path*`, destination: `http://127.0.0.1:${port}${prefix}/:path*` };
}
