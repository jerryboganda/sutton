import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Sutton 8e FCPS Workbench",
  description: "Private zero-hallucination FCPS Part 2 Diagnostic Radiology workbench",
  robots: {
    index: false,
    follow: false,
    nocache: true,
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen antialiased selection:bg-blue-500/20">
        {children}
      </body>
    </html>
  );
}
