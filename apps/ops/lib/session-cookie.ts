/**
 * Set by the operations API (LLD 7.5). The __Host- prefix makes browsers refuse it unless it is Secure,
 * host-only and for path "/", so no sibling domain can plant one.
 */
export const SESSION_COOKIE = "__Host-ops_session";
