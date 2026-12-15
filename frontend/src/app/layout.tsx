import type { Metadata } from "next";
import { Chakra_Petch, Figtree } from "next/font/google";

import { Nav } from "@/components/nav";
import { SidePanel, SidePanelProvider } from "@/components/side-panel/side-panel";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { WindowState } from "@/components/window-state";
import "./globals.css";

// Display: angular techno face for names, headings and type pills.
const display = Chakra_Petch({
  variable: "--font-chakra",
  subsets: ["latin", "latin-ext"],
  weight: ["500", "600", "700"],
});

// Body: friendly, highly legible sans for everything else.
const body = Figtree({
  variable: "--font-figtree",
  subsets: ["latin", "latin-ext"],
});

// The desktop app's build (desktop/scripts/stage.mjs) sets this: its window has no OS title bar,
// so the nav doubles as one and the page sits in "bento" tiles (globals.css, [data-shell]).
const desktop = process.env.NEXT_PUBLIC_PKA_DESKTOP === "1";

export const metadata: Metadata = {
  title: "Pokémon Knowledge Agent",
  description: "Chat with a Pokémon knowledge base and explore how every Pokémon connects.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`dark ${display.variable} ${body.variable} h-full antialiased`}
      data-shell={desktop ? "desktop" : undefined}
    >
      <body className="flex h-full flex-col overflow-hidden">
        <TooltipProvider delayDuration={300}>
          <SidePanelProvider>
            <Nav />
            <div data-shell-body className="relative flex min-h-0 flex-1">
              {children}
              <SidePanel />
            </div>
          </SidePanelProvider>
          <Toaster position="bottom-right" />
          {desktop && <WindowState />}
        </TooltipProvider>
      </body>
    </html>
  );
}
