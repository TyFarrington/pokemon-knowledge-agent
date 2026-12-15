import { Suspense } from "react";

import { ChatLoader } from "@/components/chat/chat-loader";

export default function ChatPage() {
  return (
    // The chat reads ?ask= (from the graph's "Ask about…" link) via useSearchParams.
    <Suspense fallback={<div className="starfield flex-1" />}>
      <ChatLoader />
    </Suspense>
  );
}
