import { useLinkCode, useTelegramLink, useUnlink } from "../../api/telegram";
import { clockHM, dateAndTime } from "../../lib/format";
import { s } from "../../strings";
import { Card, ErrorState, LoadingState, useNow } from "../ui";

/** Link / unlink the user's own Telegram account. The code lives only on this screen. */
export function TelegramLink({ name }: { name: string }) {
  const t = s.assistant.telegram;
  const make = useLinkCode();
  const unlink = useUnlink();
  const now = useNow();
  const code = make.data && Date.parse(make.data.expires_at) > now ? make.data : null;
  const q = useTelegramLink(code !== null);
  const failed = make.error ?? unlink.error;

  return (
    <Card title={t.title}>
      {q.isPending && <LoadingState rows={1} />}
      {q.isError && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data?.linked && (
        <div className="stack">
          <p className="small">{t.linked(q.data.telegram_username ? `@${q.data.telegram_username}` : "Telegram")}<br />
            <span className="tiny dim">{t.since(dateAndTime(q.data.linked_at))}</span></p>
          <p className="small mute">{t.ask(q.data.command)}</p>
          <button type="button" className="btn" disabled={unlink.isPending} onClick={() => { make.reset(); unlink.mutate(); }}>{t.revoke}</button>
        </div>
      )}
      {q.data && !q.data.linked && !q.data.available && (
        <p className="small mute" role="status">{t.unavailable[q.data.reason ?? "unknown"] ?? t.unavailable.unknown}</p>
      )}
      {q.data && !q.data.linked && q.data.available && (
        <div className="stack">
          <p className="small mute">{t.intro(name)}</p>
          {code && (
            <div role="status">
              <p className="small">{t.send}</p>
              <pre className="block">/link {code.code}</pre>
              <p className="tiny dim">{t.once(clockHM(code.expires_at))}</p>
            </div>
          )}
          <button type="button" className="btn" disabled={make.isPending} onClick={() => make.mutate()}>{code ? t.newCode : t.link}</button>
        </div>
      )}
      {failed && <p className="small tone-crit" role="alert">{failed.message}</p>}
    </Card>
  );
}
