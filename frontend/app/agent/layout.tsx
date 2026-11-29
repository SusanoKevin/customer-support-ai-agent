import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Agent Console",
  description: "Tickets filed by the AI support assistant, its conversations, and human decisions.",
  robots: { index: false, follow: false },
};

export default function AgentLayout({ children }: LayoutProps<"/agent">) {
  return <div className="min-h-dvh bg-bg">{children}</div>;
}
