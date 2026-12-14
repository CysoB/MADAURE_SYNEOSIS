import "./globals.css";

import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import type { Metadata } from "next";

import { Providers } from "@/components/shell/Providers";
import { Shell } from "@/components/shell/Shell";

export const metadata: Metadata = {
  title: "MADAURE SYNOESIS",
  description: "Plateforme OSINT multi-agentique et prospective (prototype)",
  robots: { index: false, follow: false },
  icons: { icon: "/favicon.svg" },
  applicationName: "Madaure Syneosis",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="fr" className={`${GeistSans.variable} ${GeistMono.variable} dark`}>
      <body className="antialiased">
        <Providers>
          <Shell>{children}</Shell>
        </Providers>
      </body>
    </html>
  );
}
