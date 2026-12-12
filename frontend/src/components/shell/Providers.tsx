"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { NuqsAdapter } from "nuqs/adapters/next/app";
import { Tooltip } from "radix-ui";
import { type ReactNode, useState } from "react";
import { Toaster } from "sonner";

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1 } },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <NuqsAdapter>
        <Tooltip.Provider>
          {children}
          <Toaster theme="dark" position="bottom-left" toastOptions={{ className: "panel" }} />
        </Tooltip.Provider>
      </NuqsAdapter>
    </QueryClientProvider>
  );
}
