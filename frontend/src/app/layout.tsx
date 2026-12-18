import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ProfPrep AI — Textbook RAG with Exact Page Citations",
  description:
    "Ask questions across your textbooks and get structured prof-exam answers with exact page numbers.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
