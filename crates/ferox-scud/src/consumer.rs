use ferox_core::{ApiVersion, Requirement, Surface};

const V1: ApiVersion = ApiVersion { major: 1, minor: 0 };

/// What Ferox needs from each surface of a provider before it uses it. The reasons, and who has to
/// decide what is open, are in docs/architecture/consumer-contract.md.
pub const REQUIREMENTS: [Requirement; 6] = [
    Requirement {
        surface: Surface::Discovery,
        version: V1,
        capabilities: &[],
        receipt: None,
        after: &[],
    },
    Requirement {
        surface: Surface::Inventory,
        version: V1,
        capabilities: &["install-reasons"],
        receipt: None,
        after: &[Surface::Discovery],
    },
    Requirement {
        surface: Surface::Preview,
        version: V1,
        capabilities: &["preview-writes-nothing", "stable-plan-id"],
        receipt: None,
        after: &[Surface::Discovery],
    },
    Requirement {
        surface: Surface::NativeExecution,
        version: V1,
        capabilities: &["approval-by-plan-id", "repeatable-request", "scoped-cancel"],
        receipt: Some(V1),
        after: &[
            Surface::Inventory,
            Surface::Preview,
            Surface::RecoveryReceipts,
        ],
    },
    Requirement {
        surface: Surface::IsolatedRoots,
        version: V1,
        capabilities: &["root-identity"],
        receipt: None,
        after: &[Surface::Discovery],
    },
    Requirement {
        surface: Surface::RecoveryReceipts,
        version: V1,
        capabilities: &["observed-outcome"],
        receipt: Some(V1),
        after: &[Surface::Discovery],
    },
];
