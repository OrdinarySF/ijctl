use crate::Result;
use serde::{Deserialize, Serialize};
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

#[cfg(unix)]
pub const SOCKET: &str = "ijctl.sock";
const MAX_REPLY: usize = 8 * 1024 * 1024;
const TIMEOUT: Duration = Duration::from_secs(45);

#[derive(Deserialize)]
pub struct Endpoint {
    pub version: u32,
    pub pid: u64,
    pub port: u16,
    pub token: String,
}

#[derive(Serialize)]
pub struct Request<'a> {
    pub op: &'a str,
    pub arg: &'a str,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Reply {
    pub pid: u64,
    pub workspace: String,
    pub transport: String,
    pub project: String,
    pub snapshot: bool,
    pub modules: u32,
    pub sources: u32,
    pub tests: u32,
    pub operation: String,
    pub argument: String,
    pub symbol: Option<String>,
    pub raw: u32,
    pub locations: Vec<String>,
    pub elapsed_us: u64,
    pub error: Option<String>,
}

trait Stream: Read + Write {}
impl<T: Read + Write> Stream for T {}

pub struct Connection {
    stream: Box<dyn Stream>,
    endpoint: Endpoint,
}

pub fn connect(endpoint: Endpoint) -> io::Result<Connection> {
    let stream: Box<dyn Stream> = if endpoint.port == 0 {
        #[cfg(unix)]
        {
            let socket = std::os::unix::net::UnixStream::connect(SOCKET)?;
            socket.set_read_timeout(Some(TIMEOUT))?;
            socket.set_write_timeout(Some(TIMEOUT))?;
            Box::new(socket)
        }
        #[cfg(not(unix))]
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "Use a loopback daemon on this platform",
        ));
    } else {
        let address = SocketAddr::from((Ipv4Addr::LOCALHOST, endpoint.port));
        let socket = TcpStream::connect_timeout(&address, Duration::from_secs(2))?;
        socket.set_nodelay(true)?;
        socket.set_read_timeout(Some(TIMEOUT))?;
        socket.set_write_timeout(Some(TIMEOUT))?;
        Box::new(socket)
    };
    Ok(Connection { stream, endpoint })
}

// Do not retry after writing: a refresh or stop may have already been executed.
impl Connection {
    pub fn call(mut self, request: &Request<'_>) -> Result<Reply> {
        let mut frame = self.endpoint.token.into_bytes();
        frame.extend_from_slice(&[1, 0, 0, 0, 0]);
        serde_json::to_writer(&mut frame, request)?;
        let size = frame.len() - 41;
        if size > 16384 {
            return Err("Request exceeds 16 KiB".into());
        }
        frame[37..41].copy_from_slice(&(size as u32).to_be_bytes());
        self.stream.write_all(&frame)?;
        let reply = read_reply(&mut self.stream)?;
        if reply.pid != self.endpoint.pid
            || reply.operation != request.op
            || reply.argument != request.arg
        {
            return Err("Reply does not match this request".into());
        }
        Ok(reply)
    }
}

fn read_reply(stream: &mut impl Read) -> Result<Reply> {
    let mut header = [0u8; 5];
    stream.read_exact(&mut header)?;
    let size = u32::from_be_bytes(header[1..].try_into()?) as usize;
    if header[0] != 1 || size == 0 || size > MAX_REPLY {
        return Err("Invalid frame header".into());
    }
    let mut body = vec![0u8; size];
    stream.read_exact(&mut body)?;
    Ok(serde_json::from_slice(&body)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_binary_oversized_and_truncated_frames() {
        for frame in [
            [2, 0, 0, 0, 1],
            [1, 0, 0, 0, 0],
            [1, 0, 0, 0, 5],
            [1, 0xff, 0xff, 0xff, 0xff],
        ] {
            assert!(read_reply(&mut frame.as_slice()).is_err());
        }
    }
}
