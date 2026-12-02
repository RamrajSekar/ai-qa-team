const steps = [
  ["Teach your product", "Add product notes and review what the QA Agent learned."],
  ["Check your stories", "Find ambiguity, missing details and conflicts with approved knowledge."],
  ["Review and approve tests", "Generate scenarios and test cases, then review the steps and expected results before approval."],
  ["Run tests manually", "Create a run from approved test cases and record what happened and the verdict for each case."],
];
export default function Workflow() {
  return <section id="how-it-works" className="lp-section lp-container">
    <p className="lp-eyebrow">How it works</p>
    <h2>From product knowledge to test results.</h2>
    <div className="lp-grid lp-four">
      {steps.map(([title, body], index) => <article className="lp-card" key={title}>
        <p className="lp-eyebrow">0{index + 1}</p>
        <h3>{title}</h3>
        <p>{body}</p>
      </article>)}
    </div>
    <p className="lp-note">Manual execution is available where enabled. Recording uploads and automated browser execution are planned.</p>
  </section>;
}
