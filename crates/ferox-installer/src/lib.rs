//! What the installer knows about the disks of a computer. It only reads.
//!
//! [`Records::read`] notes what the kernel and udev say about every block device, twice, with the
//! mounts in between. [`Records::reduce`] makes one [`Inventory`] of that: which device rests on
//! which, what is unknown, and why a disk cannot be written. If the two looks differ, there is no
//! inventory, only what differed.
//!
//! A person chooses one disk with [`Inventory::choose`]. The [`Reviewed`] disk is found again by its
//! identity, and [`Inventory::bind`] gives it to a writer only if nothing changed since.
//!
//! Records can come from a file, so every answer can be repeated without the computer.

mod identity;
mod inventory;

pub use identity::{
    Alias, Answer, Binding, Change, Choice, Choices, Cleared, DEFAULT_WIDTH, IncompleteKey, Key,
    NotChosen, Resolution, Reviewed, Scope, ScopeReason,
};
pub use inventory::{
    AmbiguousToken, Block, Capacity, Class, Code, Copies, Device, DeviceNumber, Difference, Entry,
    FileSystem, Inventory, Mount, Mounted, Observation, Place, Reason, Records, Scheme, Seed,
    ShareError, Shared, Table, TableCopy, UnreadableRow,
};
