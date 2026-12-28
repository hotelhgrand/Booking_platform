import { useCallback, useEffect, useRef, useState } from "react";

export interface AsyncState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

export interface UseAsyncDataOptions<T> {
  initialData?: T | null;
}

export function useAsyncData<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: readonly unknown[],
  options?: UseAsyncDataOptions<T>
): AsyncState<T> {
  const initialData = options?.initialData ?? null;
  const [data, setData] = useState<T | null>(initialData);
  const [loading, setLoading] = useState<boolean>(initialData === null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const skipLoadingOnMountRef = useRef<boolean>(initialData !== null);

  const reload = useCallback(() => {
    skipLoadingOnMountRef.current = false;
    setReloadNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const silentInitial = skipLoadingOnMountRef.current;
    skipLoadingOnMountRef.current = false;
    if (!silentInitial) {
      setLoading(true);
    }
    setError(null);

    loader(controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setData(result);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        const message =
          err instanceof Error ? err.message : "An unexpected error occurred while loading data.";
        if (!silentInitial) {
          setError(message);
        }
        setLoading(false);
      });

    return () => {
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, reloadNonce]);

  return { data, loading, error, reload };
}
