/*
 * Stands in for the patient API where there is no database (CI): the same answers, statuses and content types as
 * apps/backend/src/clinic/platform/api/{patient,csp_reports}.py. Usage: node contract-api.mjs <port>
 */
import http from "node:http";

const HOSPITALS = {
  "demo.localhost": {
    name: "Demo Family Clinic",
    phone: "+12025550100",
    address: "12 Example Road, Indiranagar, Bengaluru 560038",
    front_desk_hours: "Monday to Saturday, 9:00 AM to 6:00 PM",
    timezone: "Asia/Kolkata",
    default_locale: "en",
  },
};

const problem = (response, status, title, code) => {
  response.writeHead(status, { "Content-Type": "application/problem+json", "X-Request-ID": "contract-api" });
  response.end(JSON.stringify({ type: "urn:slotsense:problem:not-found", title, status, code, request_id: "contract-api", retryable: false }));
};

http
  .createServer((request, response) => {
    const host = (request.headers.host ?? "").replace(/:\d+$/, "");
    const path = request.url?.split("?")[0];
    if (path === "/healthz") return response.end("ok");
    if (path === "/api/patient/v1/csp-reports" && request.method === "POST") {
      request.resume().on("end", () => response.writeHead(204).end());
      return;
    }
    const hospital = path === "/api/patient/v1/tenant" ? HOSPITALS[host] : undefined;
    if (!hospital) return problem(response, 404, "Not found", "NOT_FOUND");
    response.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    response.end(JSON.stringify(hospital));
  })
  .listen(Number(process.argv[2]), "127.0.0.1");
