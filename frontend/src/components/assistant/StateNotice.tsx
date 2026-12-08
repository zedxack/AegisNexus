import type { AssistantStatus } from "../../api/assistant";
import { s } from "../../strings";

/** Why a question cannot be asked right now (nothing when ready and the model answers). */
export function StateNotice({ status }: { status: AssistantStatus }) {
  const { name, state, model_up } = status;
  const [title, hint] =
    state === "off" ? [s.assistant.off(name), s.assistant.offHint]
    : state === "paused" ? [s.assistant.paused(name), s.assistant.pausedHint]
    : state === "not_ready" ? [s.assistant.notReady(name), s.assistant.notReadyHint]
    : !model_up ? [s.assistant.modelDown, s.assistant.modelDownHint]
    : [null, null];
  if (!title) return null;
  return <div className="note warn" role="status"><b>{title}</b><br /><span className="mute">{hint}</span></div>;
}
