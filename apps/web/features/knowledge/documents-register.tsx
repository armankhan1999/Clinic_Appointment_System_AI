"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, BookOpen } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  getKnowledgeDocuments,
  knowledgeKeys,
  retireKnowledgeDocument,
  type KnowledgeDocument,
} from "@/lib/api/knowledge";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@slotsense/ui/table";

const day = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium" });
const CATEGORY: Record<KnowledgeDocument["category"], string> = {
  sop: "SOP",
  policy: "Policy",
  rule: "Rule",
  faq: "FAQ",
  patient_info: "Patient information",
};
const AUDIENCE: Record<KnowledgeDocument["audience"], string> = {
  staff: "Staff",
  patient: "Patients",
  both: "Staff and patients",
};
const STATUS: Record<KnowledgeDocument["status"], string> = { draft: "Draft", active: "In use", archived: "Retired" };

export function KnowledgeDocumentsPage() {
  const documents = useQuery({
    queryKey: knowledgeKeys.documents,
    queryFn: ({ signal }) => getKnowledgeDocuments(signal),
  });
  const [retiring, setRetiring] = useState<KnowledgeDocument | null>(null);
  const queryClient = useQueryClient();
  const notify = useToast();
  const refresh = () => queryClient.invalidateQueries({ queryKey: knowledgeKeys.documents });
  const retire = useMutation({
    mutationFn: (document: KnowledgeDocument) => retireKnowledgeDocument(document),
    onSuccess: () => {
      setRetiring(null);
      notify({
        tone: "success",
        title: "Document retired",
        description: "The assistant no longer uses it, from the next question on.",
      });
      return refresh();
    },
    onError: (error) => {
      if (isApiError(error) && error.code === "PRECONDITION_FAILED") void refresh();
    },
  });

  return (
    <>
      <PageHeader
        title="Knowledge documents"
        description="The hospital's controlled documents. Retiring one takes it out of the assistant's answers at once."
      />
      <div className="space-y-4">
        <RefetchNotice query={documents} what="the documents" />
        {documents.isPending ? (
          <LoadingState label="Loading the documents" rows={4} />
        ) : documents.isLoadingError ? (
          <ErrorState what="the documents" error={documents.error} onRetry={() => void documents.refetch()} />
        ) : documents.data.items.length === 0 ? (
          <EmptyState
            icon={BookOpen}
            title="No documents yet"
            description="Approved SOPs, policies and patient information appear here."
          />
        ) : (
          <div className="overflow-x-auto rounded-xl border bg-card">
            <Table aria-label="Knowledge documents">
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Code</TableHead>
                  <TableHead scope="col">Title</TableHead>
                  <TableHead scope="col">Kind</TableHead>
                  <TableHead scope="col">For</TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Review due</TableHead>
                  <TableHead scope="col">
                    <span className="sr-only">Actions</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {documents.data.items.map((document) => (
                  <TableRow key={document.id}>
                    <TableCell className="font-mono text-sm">{document.doc_code}</TableCell>
                    <TableCell className="font-medium">{document.title}</TableCell>
                    <TableCell>{CATEGORY[document.category]}</TableCell>
                    <TableCell>{AUDIENCE[document.audience]}</TableCell>
                    <TableCell>{STATUS[document.status]}</TableCell>
                    <TableCell>
                      {document.review_due_date ? day.format(new Date(document.review_due_date)) : "Not set"}
                    </TableCell>
                    <TableCell className="text-right">
                      {document.can_retire ? (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => (retire.reset(), setRetiring(document))}
                          aria-label={`Retire ${document.title}`}
                        >
                          <Archive aria-hidden /> Retire
                        </Button>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={retiring !== null}
        onOpenChange={(open) => {
          if (!open) {
            setRetiring(null);
            retire.reset();
          }
        }}
        title={`Retire "${retiring?.title ?? ""}"?`}
        description={
          <p>
            The assistant stops using this document from the next question.
            This can&apos;t be undone here.
          </p>
        }
        confirmLabel="Retire document"
        cancelLabel="Keep document"
        destructive
        pending={retire.isPending}
        error={retire.error}
        onConfirm={() => retiring && retire.mutate(retiring)}
      />
    </>
  );
}
