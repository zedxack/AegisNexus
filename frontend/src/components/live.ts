import { createContext, useContext } from "react";

/** True while the server-sent change stream is connected. */
export const LiveCtx = createContext(false);
export const useLive = (): boolean => useContext(LiveCtx);
