"use client";

import dynamic from "next/dynamic";

// Conversations live in localStorage, which the server can't see; rendering the chat only in the
// browser avoids a server/client mismatch on the conversation list.
export const ChatLoader = dynamic(
  () => import("@/components/chat/chat-app").then((m) => m.ChatApp),
  { ssr: false, loading: () => <div className="starfield flex-1" /> },
);
