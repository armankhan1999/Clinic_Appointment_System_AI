"use client";

import "./globals.css";

/** When even the layout failed: no language and no hospital are known here, so the text is in every language we have. */
export default function GlobalError({ retry }: { error: unknown; retry: () => void }) {
  return (
    <html lang="en">
      <body>
        <title>Something went wrong | SlotSense AI</title>
        <main role="alert" className="mx-auto flex max-w-xl flex-col items-start gap-4 px-5 py-12">
          <h1 className="text-display font-medium">Something went wrong on this page</h1>
          <p>Try again. If it keeps happening, call the hospital.</p>
          <div lang="hi" className="space-y-2">
            <p className="text-title font-medium">इस पेज पर कुछ गड़बड़ हो गई</p>
            <p>फिर कोशिश करें। अगर बार-बार ऐसा हो, तो अस्पताल को फ़ोन करें।</p>
          </div>
          <button
            type="button"
            onClick={() => retry()}
            className="h-12 rounded-md bg-primary px-5 font-medium text-primary-foreground"
          >
            Try again / <span lang="hi">फिर कोशिश करें</span>
          </button>
        </main>
      </body>
    </html>
  );
}
