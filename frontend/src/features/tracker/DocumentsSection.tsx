import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { ErrorAlert, SkeletonBlock } from "../../components/Feedback";
import { formatTimeInput, formatWallDate } from "../../lib/datetime";
import {
  buttonClass,
  cardClass,
  helperClass,
  inputClass,
  labelClass,
  panelTitleClass,
} from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import type { Deadline, DocumentItem } from "../../lib/types";
import {
  createDocument,
  deleteDocument,
  documentsQueryKey,
  fetchDocuments,
  updateDocument,
  type DocumentPayload,
  type DocumentUpdatePayload,
} from "./trackerApi";

function deadlineOptionLabel(deadline: Deadline): string {
  const date = formatWallDate(deadline.local_year, deadline.local_month, deadline.local_day);
  const time = formatTimeInput(deadline.local_time);
  return `${deadline.kind} \u00b7 ${date}${time ? ` ${time}` : " (date only)"}`;
}

function deadlineDueLabel(deadline: Deadline): string {
  const date = formatWallDate(deadline.local_year, deadline.local_month, deadline.local_day);
  const time = formatTimeInput(deadline.local_time);
  return time ? `${date} \u00b7 ${time}` : `${date} (date only)`;
}

export function DocumentsSection({
  opportunityId,
  deadlines,
}: {
  opportunityId: string;
  deadlines: Deadline[];
}) {
  const queryClient = useQueryClient();
  const ids = useId();
  const documentsQuery = useQuery({
    queryKey: documentsQueryKey(opportunityId),
    queryFn: ({ signal }) => fetchDocuments(opportunityId, signal),
  });

  const [adding, setAdding] = useState(false);
  const [addName, setAddName] = useState("");
  const [addRequired, setAddRequired] = useState(true);
  const [addDeadlineId, setAddDeadlineId] = useState("");
  const [addLocalError, setAddLocalError] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editRequired, setEditRequired] = useState(true);
  const [editDeadlineId, setEditDeadlineId] = useState("");
  const [editLocalError, setEditLocalError] = useState<string | null>(null);

  const [deletingId, setDeletingId] = useState<string | null>(null);

  const invalidateDocuments = () =>
    queryClient.invalidateQueries({ queryKey: documentsQueryKey(opportunityId) });

  const createMutation = useMutation({
    mutationFn: (payload: DocumentPayload) => createDocument(opportunityId, payload),
    onSuccess: () => {
      void invalidateDocuments();
      setAdding(false);
      setAddName("");
      setAddRequired(true);
      setAddDeadlineId("");
      setAddLocalError(null);
    },
  });

  const editMutation = useMutation({
    mutationFn: ({ documentId, payload }: { documentId: string; payload: DocumentUpdatePayload }) =>
      updateDocument(documentId, payload),
    onSuccess: () => {
      void invalidateDocuments();
      setEditingId(null);
      setEditLocalError(null);
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ documentId, isComplete }: { documentId: string; isComplete: boolean }) =>
      updateDocument(documentId, { is_complete: isComplete }),
    onSuccess: () => {
      void invalidateDocuments();
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (documentId: string) => deleteDocument(documentId),
    onSuccess: () => {
      void invalidateDocuments();
      setDeletingId(null);
    },
  });

  const createWakeup = useWakeupNotice(createMutation.isPending, createMutation.error);
  const documents = documentsQuery.data ?? [];
  const deadlinesById = new Map(deadlines.map((deadline) => [deadline.id, deadline]));

  function startAdd() {
    createMutation.reset();
    setAddLocalError(null);
    setAdding(true);
  }

  function handleAddSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = addName.trim();
    if (!name) {
      setAddLocalError("Enter a document name.");
      return;
    }
    setAddLocalError(null);
    const nextSortOrder = documents.reduce((max, doc) => Math.max(max, doc.sort_order), -1) + 1;
    createMutation.mutate({
      name,
      required: addRequired,
      sort_order: nextSortOrder,
      deadline_id: addDeadlineId || null,
    });
  }

  function startEdit(document: DocumentItem) {
    editMutation.reset();
    setEditLocalError(null);
    setEditingId(document.id);
    setEditName(document.name);
    setEditRequired(document.required);
    setEditDeadlineId(document.deadline_id ?? "");
  }

  function handleEditSubmit(event: FormEvent<HTMLFormElement>, documentId: string) {
    event.preventDefault();
    const name = editName.trim();
    if (!name) {
      setEditLocalError("Enter a document name.");
      return;
    }
    setEditLocalError(null);
    editMutation.mutate({
      documentId,
      payload: {
        name,
        required: editRequired,
        deadline_id: editDeadlineId || null,
      },
    });
  }

  return (
    <section aria-labelledby={`${ids}-heading`} className={`${cardClass} space-y-4`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={`${ids}-heading`} className={panelTitleClass}>
          Document checklist
        </h2>
        <button type="button" onClick={startAdd} disabled={adding} className={buttonClass("quiet")}>
          + Add document
        </button>
      </div>

      {documentsQuery.isPending ? (
        <SkeletonBlock lines={2} />
      ) : documentsQuery.isError ? (
        <ErrorAlert
          error={documentsQuery.error}
          fallback="Could not load the document checklist."
          onRetry={() => void documentsQuery.refetch()}
        />
      ) : documents.length === 0 && !adding ? (
        <p className="text-sm text-stone-600 dark:text-stone-300">
          No documents yet. Add the first item to your checklist.
        </p>
      ) : (
        <div className="space-y-2">
          {documents.map((document) => {
            const checkboxId = `${ids}-doc-${document.id}`;
            const linkedDeadline = document.deadline_id
              ? deadlinesById.get(document.deadline_id)
              : undefined;
            const isEditing = editingId === document.id;
            const isDeleting = deletingId === document.id;
            const isToggling =
              toggleMutation.isPending && toggleMutation.variables?.documentId === document.id;

            if (isEditing) {
              return (
                <form
                  key={document.id}
                  onSubmit={(event) => handleEditSubmit(event, document.id)}
                  noValidate
                  className="space-y-3 rounded-md border border-stone-300 bg-stone-50 p-3 dark:border-stone-700 dark:bg-stone-950"
                >
                  <div>
                    <label htmlFor={`${ids}-edit-name-${document.id}`} className={labelClass}>
                      Document name
                    </label>
                    <input
                      id={`${ids}-edit-name-${document.id}`}
                      type="text"
                      value={editName}
                      onChange={(event) => setEditName(event.target.value)}
                      className={inputClass}
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-4">
                    <label className="inline-flex items-center gap-2 text-sm text-stone-700 dark:text-stone-300">
                      <input
                        type="checkbox"
                        checked={editRequired}
                        onChange={(event) => setEditRequired(event.target.checked)}
                      />
                      Required
                    </label>
                    <div className="min-w-56 flex-1">
                      <label htmlFor={`${ids}-edit-deadline-${document.id}`} className={labelClass}>
                        Linked deadline (optional)
                      </label>
                      <select
                        id={`${ids}-edit-deadline-${document.id}`}
                        value={editDeadlineId}
                        onChange={(event) => setEditDeadlineId(event.target.value)}
                        className={inputClass}
                      >
                        <option value="">None</option>
                        {deadlines.map((deadline) => (
                          <option key={deadline.id} value={deadline.id}>
                            {deadlineOptionLabel(deadline)}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  {editLocalError ? <ErrorAlert error={new Error(editLocalError)} /> : null}
                  {editMutation.isError && editingId === document.id ? (
                    <ErrorAlert
                      error={editMutation.error}
                      fallback="Could not save the document."
                    />
                  ) : null}
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="submit"
                      disabled={editMutation.isPending}
                      className={buttonClass("primary")}
                    >
                      {editMutation.isPending ? "Saving\u2026" : "Save document"}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setEditingId(null);
                        editMutation.reset();
                      }}
                      disabled={editMutation.isPending}
                      className={buttonClass("secondary")}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              );
            }

            return (
              <div
                key={document.id}
                className="rounded-md border border-stone-200 p-3 dark:border-stone-800"
              >
                <div className="flex flex-wrap items-start gap-2">
                  <input
                    id={checkboxId}
                    type="checkbox"
                    checked={document.is_complete}
                    onChange={() =>
                      toggleMutation.mutate({
                        documentId: document.id,
                        isComplete: !document.is_complete,
                      })
                    }
                    disabled={isToggling}
                    className="mt-1"
                  />
                  <label
                    htmlFor={checkboxId}
                    className="min-w-0 flex-1 text-sm text-stone-900 dark:text-stone-100"
                  >
                    <span className={document.is_complete ? "line-through" : ""}>
                      {document.name}
                    </span>{" "}
                    <span className="text-stone-600 dark:text-stone-400">
                      {"\u2014"} {document.required ? "required" : "optional"}
                    </span>
                    {linkedDeadline ? (
                      <span className="block text-xs text-stone-600 dark:text-stone-400">
                        due {deadlineDueLabel(linkedDeadline)}
                      </span>
                    ) : null}
                  </label>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => startEdit(document)}
                      className={buttonClass("quiet")}
                      aria-label={`Edit document ${document.name}`}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        deleteMutation.reset();
                        setDeletingId(document.id);
                      }}
                      className={buttonClass("quiet")}
                      aria-label={`Remove document ${document.name}`}
                    >
                      Remove
                    </button>
                  </div>
                </div>

                {toggleMutation.isError && toggleMutation.variables?.documentId === document.id ? (
                  <div className="mt-2">
                    <ErrorAlert
                      error={toggleMutation.error}
                      fallback="Could not update the checklist item."
                    />
                  </div>
                ) : null}

                {isDeleting ? (
                  <div className="mt-2 space-y-2 rounded-md border border-red-200 bg-red-50 p-2 dark:border-red-900 dark:bg-red-950">
                    <p className="text-sm text-red-900 dark:text-red-200">
                      Remove {"\u201c"}
                      {document.name}
                      {"\u201d"} from the checklist?
                    </p>
                    {deleteMutation.isError ? (
                      <ErrorAlert
                        error={deleteMutation.error}
                        fallback="Could not remove the document."
                      />
                    ) : null}
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => deleteMutation.mutate(document.id)}
                        disabled={deleteMutation.isPending}
                        className={buttonClass("danger")}
                      >
                        {deleteMutation.isPending ? "Removing\u2026" : "Confirm remove"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDeletingId(null);
                          deleteMutation.reset();
                        }}
                        disabled={deleteMutation.isPending}
                        className={buttonClass("secondary")}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      )}

      {adding ? (
        <form
          onSubmit={handleAddSubmit}
          noValidate
          className="space-y-3 rounded-md border border-stone-300 bg-stone-50 p-3 dark:border-stone-700 dark:bg-stone-950"
        >
          <h3 className="text-sm font-semibold text-stone-900 dark:text-stone-100">Add document</h3>
          <div>
            <label htmlFor={`${ids}-add-name`} className={labelClass}>
              Document name
            </label>
            <input
              id={`${ids}-add-name`}
              type="text"
              value={addName}
              onChange={(event) => setAddName(event.target.value)}
              className={inputClass}
            />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 text-sm text-stone-700 dark:text-stone-300">
              <input
                type="checkbox"
                checked={addRequired}
                onChange={(event) => setAddRequired(event.target.checked)}
              />
              Required
            </label>
            {deadlines.length > 0 ? (
              <div className="min-w-56 flex-1">
                <label htmlFor={`${ids}-add-deadline`} className={labelClass}>
                  Linked deadline (optional)
                </label>
                <select
                  id={`${ids}-add-deadline`}
                  value={addDeadlineId}
                  onChange={(event) => setAddDeadlineId(event.target.value)}
                  className={inputClass}
                >
                  <option value="">None</option>
                  {deadlines.map((deadline) => (
                    <option key={deadline.id} value={deadline.id}>
                      {deadlineOptionLabel(deadline)}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
          </div>
          {createWakeup ? (
            <p role="status" aria-live="polite" className={helperClass}>
              Server waking up {"\u2014"} the free-tier backend can take up to a minute to start.
            </p>
          ) : null}
          {addLocalError ? <ErrorAlert error={new Error(addLocalError)} /> : null}
          {createMutation.isError ? (
            <ErrorAlert error={createMutation.error} fallback="Could not add the document." />
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="submit"
              disabled={createMutation.isPending}
              className={buttonClass("primary")}
            >
              {createMutation.isPending ? "Adding\u2026" : "Add document"}
            </button>
            <button
              type="button"
              onClick={() => {
                setAdding(false);
                setAddLocalError(null);
                createMutation.reset();
              }}
              disabled={createMutation.isPending}
              className={buttonClass("secondary")}
            >
              Cancel
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
