import type { Metadata } from "next";
import Link from "next/link";
import { SupportWidget } from "@/components/SupportWidget";

export const metadata: Metadata = {
  title: "Help Center",
  description: "Billing, refund, plan and troubleshooting articles. The support assistant links to these.",
};

export default function HelpLayout({ children }: LayoutProps<"/help">) {
  return (
    <div className="min-h-dvh">
      <header className="border-b border-line bg-surface">
        <nav className="mx-auto flex max-w-3xl items-center gap-2 px-4 py-3 text-sm sm:px-6">
          <Link href="/" className="flex items-center gap-2">
            <span className="flex size-7 items-center justify-center rounded-md bg-accent text-xs font-bold text-on-accent">S</span>
            <span className="font-semibold">Customer Support</span>
          </Link>
          <span className="text-muted">/</span>
          <Link href="/help" className="text-muted hover:text-fg">
            Help Center
          </Link>
        </nav>
      </header>
      <main className="mx-auto max-w-3xl px-4 pt-8 pb-32 sm:px-6">{children}</main>
      <SupportWidget />
    </div>
  );
}
