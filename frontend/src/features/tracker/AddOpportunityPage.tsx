import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ErrorAlert, ServerWakeupBanner } from "../../components/Feedback";
import {
  buttonClass,
  cardClass,
  helperClass,
  inputClass,
  labelClass,
  panelTitleClass,
} from "../../lib/styles";
import { OPPORTUNITY_STATUSES, type Opportunity, type OpportunityStatus } from "../../lib/types";
import { useWakeupNotice } from "../../lib/useWakeup";
import { effectiveUserTimeZone, useMeQuery } from "../auth/useMe";
import { DeadlineFields } from "./DeadlineFields";
import { emptyDeadlineDraft, evaluateDeadlineDraft, type DeadlineDraft } from "./deadlineDraft";
import { STATUS_LABELS } from "./labels";
import {
  DASHBOARD_QUERY_KEY,
  createOpportunity,
  emptyToNull,
  parseTagsInput,
  type DeadlinePayload,
  type OpportunityCreatePayload,
} from "./trackerApi";

let nextRowId = 0;

function newRowKey(prefix: string): string {
  nextRowId += 1;
  return `${prefix}-${nextRowId}`;
}

interface DeadlineRow {
  key: string;
  value: DeadlineDraft;
  errors: string[];
}

interface DocumentRow {
  key: string;
  name: string;
  required: boolean;
  deadlineIndex: number | null;
  error: string | null;
}

function newDeadlineRow(): DeadlineRow {
  return { key: newRowKey("deadline"), value: emptyDeadlineDraft("final"), errors: [] };
}

function newDocumentRow(): DocumentRow {
  return {
    key: newRowKey("document"),
    name: "",
    required: true,
    deadlineIndex: null,
    error: null,
  };
}

export function AddOpportunityPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const userTimeZone = effectiveUserTimeZone(meQuery.data);

  const [title, setTitle] = useState("");
  const [organisation, setOrganisation] = useState("");
  const [type, setType] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [status, setStatus] = useState<OpportunityStatus>("interested");
  const [notes, setNotes] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [deadlineRows, setDeadlineRows] = useState<DeadlineRow[]>([newDeadlineRow()]);
  const [documentRows, setDocumentRows] = useState<DocumentRow[]>([]);
  const [formError, setFormError] = useState<string | null>(null);

  const mutation = useMutation<Opportunity, Error, OpportunityCreatePayload>({
    mutationFn: (payload) => createOpportunity(payload),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY });
      navigate(`/opportunities/${created.id}`);
    },
  });

  const wakeup = useWakeupNotice(mutation.isPending, mutation.error);

  function updateDeadlineRow(key: string, nextValue: DeadlineDraft) {
    setDeadlineRows((rows) =>
      rows.map((row) => (row.key === key ? { ...row, value: nextValue, errors: [] } : row)),
    );
    if (formError) {
      setFormError(null);
    }
  }

  function addDeadlineRow() {
    setDeadlineRows((rows) => (rows.length >= 100 ? rows : [...rows, newDeadlineRow()]));
  }

  function removeDeadlineRow(index: number) {
    setDeadlineRows((rows) => rows.filter((_, rowIndex) => rowIndex !== index));
    setDocumentRows((documents) =>
      documents.map((document) => {
        if (document.deadlineIndex === null) {
          return document;
        }
        if (document.deadlineIndex === index) {
          return { ...document, deadlineIndex: null };
        }
        if (document.deadlineIndex > index) {
          return { ...document, deadlineIndex: document.deadlineIndex - 1 };
        }
        return document;
      }),
    );
  }

  function addDocumentRow() {
    setDocumentRows((rows) => (rows.length >= 200 ? rows : [...rows, newDocumentRow()]));
  }

  function updateDocumentRow(key: string, patch: Partial<DocumentRow>) {
    setDocumentRows((rows) => rows.map((row) => (row.key === key ? { ...row, ...patch } : row)));
    if (formError) {
      setFormError(null);
    }
  }

  function removeDocumentRow(key: string) {
    setDocumentRows((rows) => rows.filter((row) => row.key !== key));
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedTitle = title.trim();
    if (!trimmedTitle) {
      setFormError("Enter a title for the opportunity.");
      return;
    }

    const evaluations = deadlineRows.map((row) => evaluateDeadlineDraft(row.value));
    const rowsWithErrors = deadlineRows.map((row, index) => ({
      ...row,
      errors: evaluations[index]?.errors ?? [],
    }));
    const hasDeadlineErrors = rowsWithErrors.some((row) => row.errors.length > 0);
    setDeadlineRows(rowsWithErrors);
    if (hasDeadlineErrors) {
      setFormError("Fix the highlighted deadline fields and try again.");
      return;
    }

    const deadlinePayloads: DeadlinePayload[] = evaluations.map(
      (evaluation) => evaluation.payload as DeadlinePayload,
    );

    let hasDocumentErrors = false;
    const trimmedDocuments = documentRows.map((document, index) => {
      const name = document.name.trim();
      const error = name ? null : "Enter a document name.";
      if (!name) {
        hasDocumentErrors = true;
      }
      const deadlineIndex =
        document.deadlineIndex !== null && document.deadlineIndex < deadlineRows.length
          ? document.deadlineIndex
          : null;
      return { ...document, name, error, deadlineIndex, sortOrder: index };
    });
    setDocumentRows(trimmedDocuments);
    if (hasDocumentErrors) {
      setFormError("Give every document in the checklist a name.");
      return;
    }

    setFormError(null);
    mutation.mutate({
      title: trimmedTitle,
      organisation: emptyToNull(organisation),
      type: emptyToNull(type),
      status,
      tags: parseTagsInput(tagsInput),
      notes: emptyToNull(notes),
      source_url: emptyToNull(sourceUrl),
      deadlines: deadlinePayloads,
      documents: trimmedDocuments.map((document) => ({
        name: document.name,
        required: document.required,
        is_complete: false,
        sort_order: document.sortOrder,
        deadline_index: document.deadlineIndex,
      })),
    });
  }

  return (
    <div className="space-y-5">
      <div className="space-y-1">
        <Link
          to="/"
          className="text-sm font-medium text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
        >
          {"\u2190"} Dashboard
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900 dark:text-stone-50">
          Add opportunity
        </h1>
        <p className="text-sm text-stone-600 dark:text-stone-300">
          Enter the details manually. Deadlines are saved as Confirmed when you press Confirm &amp;
          save.
        </p>
      </div>

      <ServerWakeupBanner show={wakeup} />

      <form onSubmit={handleSubmit} noValidate className="space-y-5">
        <section className={`${cardClass} space-y-4`} aria-labelledby="add-details-heading">
          <h2 id="add-details-heading" className={panelTitleClass}>
            Details &amp; deadlines
          </h2>
          <div>
            <label htmlFor="opportunity-title" className={labelClass}>
              Opportunity title
            </label>
            <input
              id="opportunity-title"
              type="text"
              value={title}
              onChange={(event) => {
                setTitle(event.target.value);
                if (formError) setFormError(null);
              }}
              placeholder="e.g. MSc Computer Science"
              className={inputClass}
            />
          </div>

          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
                Deadlines
              </h3>
              <span className={helperClass}>
                Time zone is required on every deadline. Date-only deadlines use 00:00 in the source
                zone as the start of the day.
              </span>
            </div>
            {deadlineRows.map((row, index) => (
              <div
                key={row.key}
                className="rounded-md border border-stone-200 p-3 dark:border-stone-800"
              >
                <p className="mb-3 text-sm font-semibold text-stone-900 dark:text-stone-100">
                  Deadline {index + 1}
                </p>
                <DeadlineFields
                  value={row.value}
                  onChange={(next) => updateDeadlineRow(row.key, next)}
                  userTimeZone={userTimeZone}
                  idPrefix={row.key}
                  errors={row.errors}
                  onRemove={() => removeDeadlineRow(index)}
                  removeLabel={`Remove deadline ${index + 1}`}
                />
              </div>
            ))}
            <button
              type="button"
              onClick={addDeadlineRow}
              disabled={deadlineRows.length >= 100}
              className={buttonClass("quiet")}
            >
              + Add another deadline
            </button>
            {deadlineRows.length === 0 ? (
              <p className={helperClass}>
                No deadlines on this opportunity yet. You can add them later from the opportunity
                page.
              </p>
            ) : null}
          </div>

          <details className="rounded-md border border-stone-200 p-3 dark:border-stone-800">
            <summary className="cursor-pointer text-sm font-semibold text-stone-900 dark:text-stone-100">
              More details {"\u2014"} organisation, type, tags, status, documents, notes
            </summary>
            <div className="mt-3 space-y-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="opportunity-organisation" className={labelClass}>
                    Organisation
                  </label>
                  <input
                    id="opportunity-organisation"
                    type="text"
                    value={organisation}
                    onChange={(event) => setOrganisation(event.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="opportunity-type" className={labelClass}>
                    Type
                  </label>
                  <input
                    id="opportunity-type"
                    type="text"
                    value={type}
                    onChange={(event) => setType(event.target.value)}
                    placeholder="e.g. Master's programme, scholarship, internship"
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="opportunity-tags" className={labelClass}>
                    Tags
                  </label>
                  <input
                    id="opportunity-tags"
                    type="text"
                    value={tagsInput}
                    onChange={(event) => setTagsInput(event.target.value)}
                    placeholder="comma-separated, e.g. masters, scholarship"
                    className={inputClass}
                  />
                  <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
                    Separate tags with commas.
                  </p>
                </div>
                <div>
                  <label htmlFor="opportunity-status" className={labelClass}>
                    Status
                  </label>
                  <select
                    id="opportunity-status"
                    value={status}
                    onChange={(event) => setStatus(event.target.value as OpportunityStatus)}
                    className={inputClass}
                  >
                    {OPPORTUNITY_STATUSES.map((value) => (
                      <option key={value} value={value}>
                        {STATUS_LABELS[value]}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
                    Document checklist
                  </h3>
                  <button type="button" onClick={addDocumentRow} className={buttonClass("quiet")}>
                    + Add document
                  </button>
                </div>
                {documentRows.length === 0 ? (
                  <p className={helperClass}>No documents yet. Add items to build a checklist.</p>
                ) : null}
                {documentRows.map((document, index) => (
                  <div
                    key={document.key}
                    className="space-y-2 rounded-md border border-stone-200 p-3 dark:border-stone-800"
                  >
                    <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto_auto] sm:items-end">
                      <div>
                        <label htmlFor={`${document.key}-name`} className={labelClass}>
                          Document {index + 1} name
                        </label>
                        <input
                          id={`${document.key}-name`}
                          type="text"
                          value={document.name}
                          onChange={(event) =>
                            updateDocumentRow(document.key, {
                              name: event.target.value,
                              error: null,
                            })
                          }
                          className={inputClass}
                        />
                      </div>
                      <label className="inline-flex items-center gap-2 pb-2 text-sm text-stone-700 dark:text-stone-300">
                        <input
                          type="checkbox"
                          checked={document.required}
                          onChange={(event) =>
                            updateDocumentRow(document.key, { required: event.target.checked })
                          }
                        />
                        Required
                      </label>
                      {deadlineRows.length > 0 ? (
                        <div>
                          <label htmlFor={`${document.key}-deadline`} className={labelClass}>
                            Linked deadline
                          </label>
                          <select
                            id={`${document.key}-deadline`}
                            value={document.deadlineIndex === null ? "" : document.deadlineIndex}
                            onChange={(event) =>
                              updateDocumentRow(document.key, {
                                deadlineIndex:
                                  event.target.value === "" ? null : Number(event.target.value),
                              })
                            }
                            className={inputClass}
                          >
                            <option value="">None</option>
                            {deadlineRows.map((deadlineRow, deadlineIndex) => (
                              <option key={deadlineRow.key} value={deadlineIndex}>
                                Deadline {deadlineIndex + 1}: {deadlineRow.value.kind}{" "}
                                {deadlineRow.value.date || "(date to choose)"}
                              </option>
                            ))}
                          </select>
                        </div>
                      ) : null}
                    </div>
                    {document.error ? <ErrorAlert error={new Error(document.error)} /> : null}
                    <button
                      type="button"
                      onClick={() => removeDocumentRow(document.key)}
                      aria-label={`Remove document ${document.name || index + 1}`}
                      className={buttonClass("quiet")}
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </div>

              <div>
                <label htmlFor="opportunity-notes" className={labelClass}>
                  Notes
                </label>
                <textarea
                  id="opportunity-notes"
                  rows={4}
                  value={notes}
                  onChange={(event) => setNotes(event.target.value)}
                  className={inputClass}
                />
                <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
                  Private to you. Notes are never sent to an LLM.
                </p>
              </div>

              <div>
                <label htmlFor="opportunity-source-url" className={labelClass}>
                  Source page URL (optional)
                </label>
                <input
                  id="opportunity-source-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(event) => setSourceUrl(event.target.value)}
                  placeholder="https://example.edu/programme"
                  className={inputClass}
                />
                <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
                  Saved for reference only. Pages are not fetched in this phase.
                </p>
              </div>
            </div>
          </details>

          {formError ? <ErrorAlert error={new Error(formError)} /> : null}
          {mutation.isError ? (
            <ErrorAlert error={mutation.error} fallback="Could not save the opportunity." />
          ) : null}

          <div className="flex flex-wrap items-center gap-3 border-t border-stone-200 pt-4 dark:border-stone-800">
            <button type="submit" disabled={mutation.isPending} className={buttonClass("primary")}>
              {mutation.isPending ? "Saving\u2026" : "Confirm & save"}
            </button>
            <Link to="/" className={buttonClass("secondary")}>
              Cancel
            </Link>
            <span className={helperClass}>Your entries stay in the form if saving fails.</span>
          </div>
        </section>
      </form>
    </div>
  );
}
