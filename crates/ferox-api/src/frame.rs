use std::io::{self, ErrorKind, Read, Write};

/// The longest message that either side reads or writes.
pub const MAX_MESSAGE_BYTES: usize = 1 << 20;

#[derive(Debug, thiserror::Error)]
pub enum FrameError {
    #[error("a message of {0} bytes is longer than the allowed {MAX_MESSAGE_BYTES}")]
    TooLarge(usize),
    #[error(transparent)]
    Io(#[from] io::Error),
}

/// Reads one message. `None` means that the other side ended the connection between two messages.
/// After any error the connection cannot be used further.
pub fn read_frame(stream: &mut impl Read) -> Result<Option<Vec<u8>>, FrameError> {
    let mut length = [0; 4];
    // The end is only allowed before the first byte.
    loop {
        match stream.read(&mut length[..1]) {
            Ok(0) => return Ok(None),
            Ok(_) => break,
            Err(error) if error.kind() == ErrorKind::Interrupted => {}
            Err(error) => return Err(error.into()),
        }
    }
    stream.read_exact(&mut length[1..])?;
    let length = u32::from_be_bytes(length);
    let size = usize::try_from(length).unwrap_or(usize::MAX);
    if size > MAX_MESSAGE_BYTES {
        return Err(FrameError::TooLarge(size));
    }
    // Grows with what arrives, not with what was announced.
    let mut message = Vec::new();
    stream.take(length.into()).read_to_end(&mut message)?;
    if message.len() < size {
        return Err(io::Error::from(ErrorKind::UnexpectedEof).into());
    }
    Ok(Some(message))
}

pub fn write_frame(stream: &mut impl Write, message: &[u8]) -> Result<(), FrameError> {
    let length = u32::try_from(message.len())
        .ok()
        .filter(|_| message.len() <= MAX_MESSAGE_BYTES)
        .ok_or(FrameError::TooLarge(message.len()))?;
    stream.write_all(&length.to_be_bytes())?;
    stream.write_all(message)?;
    Ok(stream.flush()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn messages_come_back_one_by_one() {
        let mut stream = Vec::new();
        let longest = vec![b' '; MAX_MESSAGE_BYTES];
        for message in [&b"one"[..], b"", &longest] {
            write_frame(&mut stream, message).unwrap();
        }
        let mut stream = &stream[..];
        for message in [&b"one"[..], b"", &longest] {
            assert_eq!(read_frame(&mut stream).unwrap().unwrap(), message);
        }
        assert!(read_frame(&mut stream).unwrap().is_none());
    }

    #[test]
    fn a_long_and_an_unfinished_message_are_errors() {
        let too_long = vec![0; MAX_MESSAGE_BYTES + 1];
        let mut stream = Vec::new();
        assert!(matches!(
            write_frame(&mut stream, &too_long),
            Err(FrameError::TooLarge(_))
        ));
        assert!(stream.is_empty());
        assert!(matches!(
            read_frame(&mut &[0xff; 4][..]),
            Err(FrameError::TooLarge(0xffff_ffff))
        ));
        for unfinished in [&[0, 0][..], &[0, 0, 0, 3, b'a', b'b']] {
            assert!(matches!(
                read_frame(&mut &unfinished[..]),
                Err(FrameError::Io(error)) if error.kind() == ErrorKind::UnexpectedEof
            ));
        }
    }
}
