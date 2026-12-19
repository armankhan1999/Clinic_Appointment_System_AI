/** Ports and host of the servers the end-to-end tests use (see .env.example). */
export const APP_PORT = Number(process.env.PATIENT_E2E_PORT ?? 3400);
export const CUT_OFF_PORT = APP_PORT + 1;
export const API_PORT = Number(process.env.PATIENT_E2E_API_PORT ?? APP_PORT + 2);

/** A registered patient host of one hospital. Browsers resolve every *.localhost name to this machine. */
export const HOST = process.env.PATIENT_E2E_HOST ?? "demo.localhost";
