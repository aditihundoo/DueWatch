import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { ErrorCard, SkeletonBlock } from "../../components/Feedback";
import { useMeQuery } from "./useMe";

export function RequireAuth({ children }: { children: ReactNode }) {
  const meQuery = useMeQuery();

  if (meQuery.isPending) {
    return (
      <div className="space-y-4" aria-busy="true">
        <SkeletonBlock lines={2} />
        <SkeletonBlock lines={4} />
      </div>
    );
  }
  if (meQuery.isError) {
    return (
      <ErrorCard
        title="Could not check your session"
        error={meQuery.error}
        fallback="Could not check your session."
        onRetry={() => void meQuery.refetch()}
      />
    );
  }
  if (!meQuery.data) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}
