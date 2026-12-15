import { NextResponse } from "next/server";

// /dev/* holds personal debugging pages (the 3D idle review): a plain 404 unless this is a
// development server (`pnpm dev`) with ENABLE_DEV_PAGES=1 set in the frontend's environment
// (frontend/.env.local, which git ignores). A production build never serves them, even if the
// flag leaks into its environment. The data they read is the public model list the Pokédex uses.
export function proxy() {
  if (process.env.NODE_ENV === "development" && process.env.ENABLE_DEV_PAGES === "1") {
    return NextResponse.next();
  }
  return new NextResponse("Not found", { status: 404 });
}

export const config = {
  matcher: "/dev/:path*",
};
