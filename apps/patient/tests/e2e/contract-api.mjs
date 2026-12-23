/*
 * Stands in for the patient API where there is no database (CI): the same answers, statuses and content types as
 * apps/backend/src/clinic/platform/api/{patient,csp_reports}.py, the directory, the family and a doctor's free times.
 * Usage: node contract-api.mjs <port>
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

// The directory of clinic/org/api/patient_directory.py: 50 published doctors in their neutral order, 20 a page.
const DOCTORS = Array.from({ length: 50 }, (_, index) => ({
  slug: `dr-test-${String(index + 1).padStart(2, "0")}`,
  name: `Dr. Test ${String(index + 1).padStart(2, "0")}`,
  specialty: index % 2 === 0 ? "Cardiology" : "Orthopaedics",
  department: index % 2 === 0 ? "Cardiology" : "Orthopaedics",
  qualifications: "MBBS, MD",
  languages: ["en", "hi"],
  consult_modes: ["in_person"],
  bio: index === 0 ? "Sees adults with heart conditions." : null,
  bio_ai_assisted: index === 0,
  fee_paise: 80000,
  registration_council: "Karnataka Medical Council",
  registration_number: `KMC-${100000 + index}`,
  hpr_id: null,
  registration_checked: index === 0,
  branches: [{ name: "Indiranagar", city: "Bengaluru" }],
  next_slot: { start: new Date(Date.UTC(2031, 2, 17, 3, 30 + index)).toISOString(), branch_name: "Indiranagar", time_zone: "Asia/Kolkata" },
  distance_km: null,
}));
const PAGE = 20;

// GET /family of clinic/patients/api/patient.py for a signed-in holder: Asha and her son Rohan.
const SESSION_COOKIE = "__Host-ss_pt=";
const FAMILY = {
  members: [
    { person_id: "0190a000-0000-7000-8000-000000000001", link_id: "0190a000-0000-7000-8000-0000000000f1", full_name: "Asha Verma", relationship: "self",
      date_of_birth: "1985-02-14", sex: "female", can_book: true, is_guardian: false, date_of_birth_waiting: false },
    { person_id: "0190a000-0000-7000-8000-000000000002", link_id: "0190a000-0000-7000-8000-0000000000f2", full_name: "Rohan Verma", relationship: "child",
      date_of_birth: "2015-07-03", sex: "male", can_book: true, is_guardian: true, date_of_birth_waiting: false },
  ],
  max_members: 6,
  room_left: 4,
  relationships: [],
  consent_texts: [],
  today: "2031-03-16",
};

// GET /availability of clinic/scheduling/api/patient.py: three free times of any listed doctor at one branch.
const BRANCH = "0190a000-0000-7000-8000-0000000000b1";
const freeTime = (day, hour, minute) => ({
  branch_id: BRANCH,
  branch_name: "Indiranagar",
  start: new Date(Date.UTC(2031, 2, day, hour - 5, minute - 30)).toISOString(),
  end: new Date(Date.UTC(2031, 2, day, hour - 5, minute)).toISOString(),
  time_zone: "Asia/Kolkata",
});
const TIMES = [freeTime(17, 9, 30), freeTime(17, 10, 0), freeTime(18, 9, 30)];

const json = (response, body) => {
  response.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  response.end(JSON.stringify(body));
};

function directory(response, query) {
  const text = (query.get("q") ?? "").toLowerCase();
  const found = DOCTORS.filter((doctor) => doctor.specialty.toLowerCase().includes(text));
  const cursor = query.get("cursor");
  const start = cursor === null ? 0 : found.findIndex((doctor) => doctor.slug === cursor) + 1;
  if (cursor !== null && start === 0) return problem(response, 422, "Start the list again", "INVALID_CURSOR");
  const items = found.slice(start, start + PAGE);
  const more = start + PAGE < found.length;
  json(response, { items, next_cursor: more ? items.at(-1).slug : null, order_rule: "next_free_slot_then_distance_then_language" });
}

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
    const known = HOSPITALS[host];
    const url = new URL(request.url ?? "/", "http://contract-api");
    if (known && path === "/api/patient/v1/doctors") return directory(response, url.searchParams);
    const slug = known ? /^\/api\/patient\/v1\/doctors\/([a-z0-9-]{3,80})$/.exec(path ?? "")?.[1] : undefined;
    const doctor = DOCTORS.find((each) => each.slug === slug);
    if (doctor) return json(response, doctor);
    if (known && path === "/api/patient/v1/family") {
      if (!(request.headers.cookie ?? "").includes(SESSION_COOKIE)) return problem(response, 401, "Sign in", "UNAUTHENTICATED");
      return json(response, FAMILY);
    }
    if (known && path === "/api/patient/v1/availability") {
      const listed = DOCTORS.find((each) => each.slug === url.searchParams.get("doctor"));
      if (!listed) return problem(response, 404, "Doctor not found", "NOT_FOUND");
      return json(response, { doctor_name: listed.name, slots: TIMES });
    }
    const hospital = path === "/api/patient/v1/tenant" ? known : undefined;
    if (!hospital) return problem(response, 404, "Not found", "NOT_FOUND");
    response.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    response.end(JSON.stringify(hospital));
  })
  .listen(Number(process.argv[2]), "127.0.0.1");
