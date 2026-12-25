import type { Session } from "@/lib/api/schemas";

/**
 * Permission codes this app asks about (backend LLD 11.4). The server decides every request again: here they
 * only hide what would be refused.
 */
export type PermissionCode =
  | "analytics.read"
  | "answers.manage"
  | "appointments.arrive"
  | "appointments.book"
  | "appointments.read"
  | "assistant.settings.manage"
  | "assistant.usage.read"
  | "audit.read"
  | "branches.manage"
  | "channels.manage"
  | "channels.read"
  | "consent_notices.manage"
  | "conversations.read"
  | "departments.manage"
  | "doctors.manage"
  | "doctors.read"
  | "doctors.schedule.manage"
  | "fees.manage"
  | "insurance.manage"
  | "knowledge.publish"
  | "knowledge.read"
  | "organisation.manage"
  | "organisation.read"
  | "patients.identity.decide"
  | "patients.read"
  | "patients.search"
  | "payers.manage"
  | "payers.read"
  | "payments.collect"
  | "payments.counter"
  | "payments.gateways.manage"
  | "payments.read"
  | "payments.rules.manage"
  | "payments.rules.read"
  | "privacy_contacts.manage"
  | "profile.publish"
  | "queue.displays.manage"
  | "queue.operate"
  | "queue.prioritise"
  | "queue.read"
  | "reconciliation.manage"
  | "refunds.approve"
  | "refunds.read"
  | "refunds.request"
  | "retention.manage"
  | "rights_requests.create"
  | "rights_requests.manage"
  | "settings.read"
  | "settings.write"
  | "staff.manage"
  | "staff.read"
  | "staff.roles.grant"
  | "staff.roles.grant_all"
  | "tenant.texts.approve"
  | "tenant.texts.read"
  | "tenant.texts.write";

/** Whether the person holds one of the permissions anywhere. */
export function can(session: Session | undefined, ...anyOf: PermissionCode[]): boolean {
  return anyOf.some((code) => session?.permissions.includes(code));
}
