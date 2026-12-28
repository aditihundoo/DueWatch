import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiPatch, apiPost } from "../../lib/api";
import { buttonClass, helperClass } from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import { ErrorAlert, ServerWakeupBanner } from "../../components/Feedback";
import { ME_QUERY_KEY, useMeQuery } from "./useMe";
import type { MeResponse } from "../../lib/types";

export function EmailSettings() {
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const me = meQuery.data ?? null;
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [testMessage, setTestMessage] = useState<string | null>(null);

  const toggleMutation = useMutation({
    mutationFn: (enabled: boolean) =>
      apiPatch<MeResponse>("/api/v1/me", { email_reminders_enabled: enabled }),
    onSuccess: async (updated) => {
      await queryClient.cancelQueries({ queryKey: ME_QUERY_KEY });
      queryClient.setQueryData<MeResponse | null>(ME_QUERY_KEY, (previous) => ({
        ...(previous ?? updated),
        ...updated,
      }));
      setSavedMessage(
        updated.email_reminders_enabled
          ? "Email reminders turned on."
          : "Email reminders turned off.",
      );
      setTestMessage(null);
    },
  });

  const testMutation = useMutation({
    mutationFn: () => apiPost<{ status: "sent" }>("/api/v1/me/test-email"),
    onSuccess: () => {
      setTestMessage("Test email sent to your sign-in email address.");
      setSavedMessage(null);
    },
  });

  const activeError = toggleMutation.error ?? testMutation.error;
  const wakeup = useWakeupNotice(toggleMutation.isPending || testMutation.isPending, activeError);

  if (meQuery.isPending) {
    return (
      <p className="mt-2 text-sm text-stone-600 dark:text-stone-300">Loading email settings…</p>
    );
  }
  if (!me) {
    return (
      <p className="mt-2 text-sm text-stone-600 dark:text-stone-300">
        Sign in to manage email reminders and send a test email.
      </p>
    );
  }

  return (
    <div className="mt-3 space-y-4">
      <ServerWakeupBanner show={wakeup} />
      <label className="flex items-start gap-3 text-sm text-stone-800 dark:text-stone-200">
        <input
          type="checkbox"
          className="mt-1 h-4 w-4 rounded border-stone-300 accent-teal-700 dark:border-stone-600"
          checked={me.email_reminders_enabled}
          disabled={toggleMutation.isPending}
          onChange={(event) => {
            setSavedMessage(null);
            setTestMessage(null);
            toggleMutation.mutate(event.target.checked);
          }}
        />
        <span>
          <span className="font-medium text-stone-900 dark:text-stone-100">Email reminders</span>
          <span className={`mt-1 block ${helperClass}`}>
            Send deadline reminder emails to your sign-in address. This account-wide switch applies
            to every opportunity, including ones using the default reminder schedule.
          </span>
        </span>
      </label>

      {toggleMutation.isError ? (
        <ErrorAlert error={toggleMutation.error} fallback="Could not save email setting." />
      ) : null}
      {savedMessage ? (
        <p role="status" className="text-sm text-teal-800 dark:text-teal-300">
          {savedMessage}
        </p>
      ) : null}

      <div className="border-t border-stone-200 pt-4 dark:border-stone-800">
        <p className="text-sm text-stone-700 dark:text-stone-300">
          Send a test email only to the address on your signed-in account. It works even while email
          reminders are off, is rate limited, and counts toward the daily email limit.
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={buttonClass("secondary")}
            disabled={testMutation.isPending}
            onClick={() => {
              setSavedMessage(null);
              setTestMessage(null);
              testMutation.mutate();
            }}
          >
            {testMutation.isPending ? "Sending…" : "Send test email"}
          </button>
          {testMessage ? (
            <p role="status" className="text-sm text-teal-800 dark:text-teal-300">
              {testMessage}
            </p>
          ) : null}
        </div>
        {testMutation.isError ? (
          <div className="mt-3">
            <ErrorAlert error={testMutation.error} fallback="Could not send the test email." />
          </div>
        ) : null}
      </div>
    </div>
  );
}
