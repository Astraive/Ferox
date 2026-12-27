use ferox_api::{ErrorCode, Refusal, Service};
use ferox_core::{Journal, OPERATIONS_DIRECTORY, OperationId, Record, Status};

/// Answers for the running system in this process, with the rights of whoever started it.
pub struct ThisSystem;

impl Service for ThisSystem {
    fn status(&self) -> Result<Status, Refusal> {
        Ok(Status::read())
    }

    fn operation_record(&self, id: &OperationId) -> Result<Option<Record>, Refusal> {
        Journal::new(OPERATIONS_DIRECTORY)
            .record(id)
            .map_err(|error| Refusal::new(ErrorCode::Failed, error.to_string()))
    }
}
