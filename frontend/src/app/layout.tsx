import type { Metadata, Viewport } from "next";
import "@fontsource-variable/hanken-grotesk/wght.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "ESTARA — AI property sales assistant ",
  description:
    "ESTARA answers property enquiries, matches homes from approved data and arranges site visits.",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
