// Page errors that come from the Home Assistant frontend itself, not from this integration.
// The 2026.5 frontend rejects a skipped view transition without catching it.
const FRONTEND_PAGE_ERRORS = new Set(["Transition was skipped"]);

function collectPageError(errors) {
  return (error) => {
    if (!FRONTEND_PAGE_ERRORS.has(error.message)) errors.push(error.message);
  };
}

module.exports = { collectPageError };
