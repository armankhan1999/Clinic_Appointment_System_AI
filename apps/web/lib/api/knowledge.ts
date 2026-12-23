import { z } from "zod";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * The controlled-document register (E10-S04-AC4, E21; backend LLD api-knowledge). Retiring sends the version
 * the list was read at (`If-Match`); a 412 means someone else changed the document first.
 */

export const knowledgeDocumentSchema = z.object({
  id: z.string(),
  doc_code: z.string(),
  title: z.string(),
  category: z.enum(["sop", "policy", "rule", "faq", "patient_info"]),
  audience: z.enum(["staff", "patient", "both"]),
  branch_id: z.string().nullable(),
  department_id: z.string().nullable(),
  status: z.enum(["draft", "active", "archived"]),
  version: z.number().int(),
  review_due_date: z.string().nullable(),
  updated_at: z.string(),
  can_retire: z.boolean(),
});
export type KnowledgeDocument = z.infer<typeof knowledgeDocumentSchema>;

const documentsSchema = z.object({ items: z.array(knowledgeDocumentSchema) });

export const knowledgeKeys = { documents: ["knowledge-documents"] as const };

export const getKnowledgeDocuments = (signal?: AbortSignal) =>
  apiRequest("/knowledge/documents", documentsSchema, { signal });

/** The document leaves the assistant's search at once; 412 PRECONDITION_FAILED when it changed meanwhile. */
export const retireKnowledgeDocument = (document: KnowledgeDocument) =>
  apiRequestWithEtag(`/knowledge/documents/${encodeURIComponent(document.id)}/retire`, knowledgeDocumentSchema, {
    method: "POST",
    ifMatch: `"${document.version}"`,
  });
