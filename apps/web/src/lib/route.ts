// Where the console is, kept in the URL's hash so a case can be linked and the
// back button works, with no router and no server configuration.
export type CaseGroup = "waiting" | "open" | "all";

export type ModelMoment = "handed_to_carrier" | "ordered";

export type Route =
  | { view: "queue" }
  | { view: "cases"; group: CaseGroup }
  | { view: "case"; id: string }
  | { view: "model"; moment: ModelMoment }
  | { view: "replays" }
  | { view: "replay"; id: string };

const GROUPS: readonly CaseGroup[] = ["waiting", "open", "all"];

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, "");
  const [first, second] = path.split("/");
  if (first === "case" && second) return { view: "case", id: decodeURIComponent(second) };
  if (first === "model") {
    return { view: "model", moment: second === "ordered" ? "ordered" : "handed_to_carrier" };
  }
  if (first === "replays") return { view: "replays" };
  if (first === "replay" && second) return { view: "replay", id: decodeURIComponent(second) };
  if (first === "cases") {
    const group = GROUPS.find((g) => g === second) ?? "waiting";
    return { view: "cases", group };
  }
  return { view: "queue" };
}

export function href(route: Route): string {
  switch (route.view) {
    case "queue":
      return "#/";
    case "cases":
      return route.group === "waiting" ? "#/cases" : `#/cases/${route.group}`;
    case "case":
      return `#/case/${encodeURIComponent(route.id)}`;
    case "model":
      return route.moment === "ordered" ? "#/model/ordered" : "#/model";
    case "replays":
      return "#/replays";
    case "replay":
      return `#/replay/${encodeURIComponent(route.id)}`;
  }
}
