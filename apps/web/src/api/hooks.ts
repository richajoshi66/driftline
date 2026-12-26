import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useRef } from "react";
import { initial, reduce, type Connection } from "../lib/live";
import type { CaseGroup } from "../lib/route";
import { loadSession, request, send } from "./client";
import {
  CaseDetail,
  CaseList,
  CaseMetrics,
  Clock,
  CurrentModel,
  LiveDrift,
  ModelReport,
  Queue,
  Replay,
  ReplayList,
  type DecisionBody,
  type Moment,
} from "./schemas";
import { openStream } from "./stream";

export const PAGE = 50;
/** At most one queue refetch this often while changes stream in. */
export const REFRESH_MS = 2000;
/** Without the stream, poll instead. */
export const POLL_MS = 10_000;
/** After the stream gives up (the API is down), try again this much later. */
export const REOPEN_MS = 10_000;
/** The stream closes now and then and the browser reopens it at once: only a
 * gap longer than this shows as reconnecting. */
export const GRACE_MS = 4000;

export const keys = {
  queue: (minRisk: number | null) => ["queue", minRisk] as const,
  clock: ["clock"] as const,
  model: (moment: Moment, month: string | null) => ["model", moment, month] as const,
  cases: (group: CaseGroup) => ["cases", group] as const,
  case: (id: string) => ["case", id] as const,
  metrics: ["cases", "metrics"] as const,
  report: (moment: Moment) => ["report", moment] as const,
  drift: (moment: Moment) => ["drift", moment] as const,
  session: ["session"] as const,
  replays: ["replays"] as const,
  replay: (id: string) => ["replays", id] as const,
};

export function useQueue(minRisk: number | null, connection: Connection) {
  return useInfiniteQuery({
    queryKey: keys.queue(minRisk),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const params = new URLSearchParams({ limit: String(PAGE) });
      if (minRisk !== null) params.set("min_risk", String(minRisk));
      if (pageParam) params.set("cursor", pageParam);
      return request(`/api/v1/shipments?${params.toString()}`, Queue);
    },
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: connection === "live" ? false : POLL_MS,
  });
}

export function useClock(connection: Connection) {
  return useQuery({
    queryKey: keys.clock,
    queryFn: () => request("/api/v1/clock", Clock),
    refetchInterval: connection === "live" ? false : POLL_MS,
  });
}

/** The model in service for a dataset month: monthly models start on the 1st. */
export function useModel(moment: Moment, month: string | null) {
  return useQuery({
    queryKey: keys.model(moment, month),
    queryFn: () => {
      const at = month ? `&at=${month}-01T00:00:00` : "";
      return request(`/api/v1/models/current?moment=${moment}${at}`, CurrentModel);
    },
    enabled: month !== null,
    staleTime: Infinity,
  });
}

/** The committed evaluation never changes while the console is open. */
export function useModelReport(moment: Moment) {
  return useQuery({
    queryKey: keys.report(moment),
    queryFn: () => request(`/api/v1/models/report?moment=${moment}`, ModelReport),
    staleTime: Infinity,
  });
}

export function useLiveDrift(moment: Moment, connection: Connection) {
  return useQuery({
    queryKey: keys.drift(moment),
    queryFn: () => request(`/api/v1/models/drift?moment=${moment}`, LiveDrift),
    refetchInterval: connection === "live" ? 30_000 : POLL_MS,
  });
}

/** Refreshed with the case lists: the "cases" key prefix covers it. */
export function useCaseMetrics(connection: Connection) {
  return useQuery({
    queryKey: keys.metrics,
    queryFn: () => request("/api/v1/cases/metrics", CaseMetrics),
    refetchInterval: connection === "live" ? false : POLL_MS,
  });
}

export function useCases(group: CaseGroup, connection: Connection) {
  return useQuery({
    queryKey: keys.cases(group),
    queryFn: () => request(`/api/v1/cases?state=${group}&limit=50`, CaseList),
    refetchInterval: connection === "live" ? false : POLL_MS,
  });
}

export function useCase(id: string) {
  return useQuery({
    queryKey: keys.case(id),
    queryFn: () => request(`/api/v1/cases/${encodeURIComponent(id)}`, CaseDetail),
  });
}

/** Send a decision; the answer is the case after the graph has run on. */
export function useDecide(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: DecisionBody) =>
      send(`/api/v1/cases/${encodeURIComponent(id)}/decision`, body, CaseDetail),
    onSuccess: (detail) => {
      client.setQueryData(keys.case(id), detail);
      void client.invalidateQueries({ queryKey: ["cases"] });
    },
  });
}

/** The visitor's session: it sets the cookie and keeps the CSRF token for writes. */
export function useSession() {
  return useQuery({ queryKey: keys.session, queryFn: loadSession, staleTime: 60_000 });
}

/** Start the agent on an unstarted case now, as one of the visitor's live runs. */
export function useRunCase(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => send(`/api/v1/cases/${encodeURIComponent(id)}/run`, {}, CaseDetail),
    onSuccess: (detail) => {
      client.setQueryData(keys.case(id), detail);
      void client.invalidateQueries({ queryKey: ["cases"] });
    },
    // Counted or not, the runs left may have changed.
    onSettled: () => void client.invalidateQueries({ queryKey: keys.session }),
  });
}

/** The recorded replays are files: they never change while the console is open. */
export function useReplays() {
  return useQuery({
    queryKey: keys.replays,
    queryFn: () => request("/api/v1/replays", ReplayList),
    staleTime: Infinity,
  });
}

export function useReplay(id: string) {
  return useQuery({
    queryKey: keys.replay(id),
    queryFn: () => request(`/api/v1/replays/${encodeURIComponent(id)}`, Replay),
    staleTime: Infinity,
  });
}

/** Follow the stream: the clock, which orders just changed, and restarts. */
export function useLive() {
  const client = useQueryClient();
  const [state, dispatch] = useReducer(reduce, initial);
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingCases = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let close: (() => void) | null = null;
    let reopen: ReturnType<typeof setTimeout> | null = null;
    let grace: ReturnType<typeof setTimeout> | null = null;
    const refresh = () => {
      if (pending.current) return;
      pending.current = setTimeout(() => {
        pending.current = null;
        void client.invalidateQueries({ queryKey: ["queue"] });
      }, REFRESH_MS);
    };
    const connect = () => {
      close = openStream({
        open: () => {
          if (grace) clearTimeout(grace);
          grace = null;
          dispatch({ type: "open" });
        },
        lost: (closed) => {
          if (closed) {
            dispatch({ type: "lost", closed });
            close?.();
            reopen = setTimeout(connect, REOPEN_MS);
          } else {
            grace ??= setTimeout(() => {
              grace = null;
              dispatch({ type: "lost", closed: false });
            }, GRACE_MS);
          }
        },
        clock: (frame) => {
          dispatch({
            type: "clock",
            epoch: frame.epoch,
            datasetTime: frame.dataset_time,
            now: Date.now(),
          });
        },
        cased: (note) => {
          if (note.case_id) void client.invalidateQueries({ queryKey: keys.case(note.case_id) });
          if (pendingCases.current) return;
          pendingCases.current = setTimeout(() => {
            pendingCases.current = null;
            void client.invalidateQueries({ queryKey: ["cases"] });
          }, REFRESH_MS);
        },
        changed: (note) => {
          if (note.order_id === undefined) return;
          dispatch({ type: "changed", epoch: note.epoch, orderId: note.order_id, now: Date.now() });
          refresh();
        },
        restarted: (epoch) => {
          dispatch({ type: "restarted", epoch });
        },
      });
    };
    connect();
    return () => {
      close?.();
      if (reopen) clearTimeout(reopen);
      if (grace) clearTimeout(grace);
      if (pending.current) clearTimeout(pending.current);
      pending.current = null;
      if (pendingCases.current) clearTimeout(pendingCases.current);
      pendingCases.current = null;
    };
  }, [client]);

  // A restart wipes the world: drop the pages held, and start from the top.
  useEffect(() => {
    if (state.restarts > 0) {
      void client.resetQueries({ queryKey: ["queue"] });
      void client.resetQueries({ queryKey: ["cases"] });
    }
  }, [client, state.restarts]);

  return state;
}
