/**
 * Landing header for the New job page.
 *
 * Sits above the form rather than on a route of its own: someone arriving for
 * the first time gets the explanation, and someone who already knows the tool
 * scrolls past it to the URL field. A separate /about route would cost a click
 * for everyone and be read by almost nobody.
 *
 * Every claim here is one the service actually makes good on, and the numbers
 * match the defaults in `app/core/config.py`.
 */

const STEPS = [
  {
    title: 'Paste a URL',
    body: 'Any public page with a repeating list — product grids, job boards, directories, news indexes.',
  },
  {
    title: 'Auto-detect the fields',
    body: 'Finds the largest repeating structure on the page and proposes columns, already typed. No selectors to write.',
  },
  {
    title: 'Preview before you run',
    body: 'Five real rows in about a second, with a match rate per field, so you confirm it works before sending 50 requests.',
  },
  {
    title: 'Run and export',
    body: 'Live progress, duplicates removed, a 0–100 quality score, then download as CSV, Excel or JSON.',
  },
]

const PROOF = [
  'No CSS knowledge needed',
  'Preview before you run',
  'Quality scored 0–100',
  'robots.txt respected',
]

export default function Landing() {
  return (
    <section className="landing" aria-labelledby="landing-title">
      <div className="hero">
        <p className="hero-eyebrow">Automated web data extraction</p>
        <h1 id="landing-title" className="hero-title">
          Turn any website into a clean spreadsheet
        </h1>
        <p className="hero-sub">
          Paste a URL. WebScrape Pro finds the fields, cleans the values, checks
          the result, and hands you a dataset you can open in Excel.
        </p>
        <ul className="hero-chips">
          {PROOF.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>

      <div className="steps">
        {STEPS.map((step, index) => (
          <article className="step" key={step.title}>
            <span className="step-number" aria-hidden="true">
              {index + 1}
            </span>
            <h3>{step.title}</h3>
            <p>{step.body}</p>
          </article>
        ))}
      </div>
    </section>
  )
}
