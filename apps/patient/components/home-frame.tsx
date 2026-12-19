interface HomeFrameProps {
  sign: React.ReactNode;
  counter: React.ReactNode;
  details: React.ReactNode;
}

/**
 * The home page as the front of a hospital: the sign over the door, and the front desk just below it. The frame is
 * apart from its content so that the loading page has exactly the same shape.
 */
export function HomeFrame({ sign, counter, details }: HomeFrameProps) {
  return (
    <>
      {/* The light rises from below and is gone before the top, where the plain header begins. */}
      <div className="bg-navy-deep bg-[radial-gradient(90%_115%_at_0%_100%,rgb(105_60_244/0.5),transparent_65%),radial-gradient(70%_95%_at_100%_100%,rgb(195_96_179/0.32),transparent_65%)] text-white">
        <div className="mx-auto max-w-5xl px-side pt-8 pb-28 md:px-8 md:pt-14 lg:pt-32 lg:pb-12">
          <div className="lg:max-w-[calc(100%-29rem)]">{sign}</div>
        </div>
      </div>
      <div className="mx-auto grid max-w-5xl grid-cols-1 gap-8 px-side pb-12 md:px-8 lg:grid-cols-[1fr_25rem] lg:gap-16">
        <div className="relative -mt-16 rounded-2xl bg-card p-side shadow-raised md:p-8 lg:order-last lg:-mt-40 lg:self-start">
          {counter}
        </div>
        <div className="px-side md:px-8 lg:px-0 lg:pt-10">{details}</div>
      </div>
    </>
  );
}
