use ferox_api::{
    Consent, Diagnosis, ErrorCode, History, PackageChange, Reconciliation, Refusal, Service,
};
use ferox_core::{Digest, OperationId, Plan, Record, Status};

/// Answers for the running system in this process, with the rights of whoever started it. That is
/// enough for a status. Everything else needs to know who asks, which only the daemon does.
pub struct ThisSystem;

fn no_daemon<T>() -> Result<T, Refusal> {
    let message = "feroxd does not run, and only a status works without it; \
                   start it with `systemctl start feroxd`";
    Err(Refusal::new(ErrorCode::Failed, message))
}

impl Service for ThisSystem {
    fn status(&self) -> Result<Status, Refusal> {
        Ok(Status::read())
    }

    fn operation_record(&self, _: &OperationId) -> Result<Option<Record>, Refusal> {
        no_daemon()
    }

    fn history(&self, _: Option<&OperationId>) -> Result<History, Refusal> {
        no_daemon()
    }

    fn diagnosis(&self, _: &OperationId) -> Result<Option<Diagnosis>, Refusal> {
        no_daemon()
    }

    fn preview_packages(&self, _: PackageChange) -> Result<Plan, Refusal> {
        no_daemon()
    }

    fn waiting_plan(&self, _: &Digest) -> Result<Option<Plan>, Refusal> {
        no_daemon()
    }

    fn approve(&self, _: Consent) -> Result<Diagnosis, Refusal> {
        no_daemon()
    }

    fn reconcile(&self, _: Reconciliation) -> Result<Diagnosis, Refusal> {
        no_daemon()
    }
}
