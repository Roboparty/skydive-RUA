// SPDX-FileCopyrightText: 2026 RoboParty
// SPDX-License-Identifier: GPL-3.0-only

// ruad is a per-session WebRTC process. Only media and session events cross
// its stdio pipes. Account credentials stay in the parent process.
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"sync"
	"sync/atomic"
	"time"

	"github.com/pion/webrtc/v4"
	"github.com/pion/webrtc/v4/pkg/media"
)

const maxPacket = 16 << 20
const fps = 24
const period = time.Second / fps

var writeMu sync.Mutex

func emit(msg any) {
	writeMu.Lock()
	defer writeMu.Unlock()
	_ = json.NewEncoder(os.Stdout).Encode(msg)
}

func readPacket(r io.Reader) ([]byte, error) {
	var n uint32
	if err := binary.Read(r, binary.BigEndian, &n); err != nil {
		return nil, err
	}
	if n == 0 || n > maxPacket {
		return nil, errors.New("invalid packet length")
	}
	b := make([]byte, n)
	_, err := io.ReadFull(r, b)
	return b, err
}

type picture struct {
	seq  uint64
	jpeg []byte
}

// x264 inserts one access unit delimiter per encoded picture. Group all
// parameter sets and slices for that picture into a single RTP sample.
func splitUnit(b []byte, eof bool) (int, []byte, error) {
	if len(b) > 5 {
		if i := bytes.Index(b[5:], []byte{0, 0, 0, 1, 9}); i >= 0 {
			return i + 5, b[:i+5], nil
		}
	}
	if eof && len(b) > 0 {
		return len(b), b, nil
	}
	return 0, nil, nil
}

func encode(ctx context.Context, latest *atomic.Pointer[picture], track *webrtc.TrackLocalStaticSample) error {
	encoder := os.Getenv("RUA_FFMPEG")
	if encoder == "" {
		encoder = "ffmpeg"
	}
	c := exec.CommandContext(ctx, encoder, "-nostdin", "-hide_banner", "-loglevel", "error",
		"-fflags", "+discardcorrupt", "-probesize", "32", "-analyzeduration", "0", "-f", "mjpeg", "-framerate", fmt.Sprint(fps), "-i", "pipe:0",
		"-an", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-tune", "zerolatency", "-profile:v", "baseline",
		"-pix_fmt", "yuv420p", "-crf", "22", "-level", "3.1", "-bsf:v", "filter_units=remove_types=6", "-x264-params", fmt.Sprintf("aud=1:keyint=%[1]d:min-keyint=%[1]d:scenecut=0:repeat-headers=1", fps), "-f", "h264", "pipe:1")
	hideWindow(c)
	in, err := c.StdinPipe()
	if err != nil {
		return err
	}
	out, err := c.StdoutPipe()
	if err != nil {
		return err
	}
	if err = c.Start(); err != nil {
		return err
	}
	defer func() { _ = in.Close(); _ = c.Process.Kill(); _ = c.Wait() }()
	ids := make(chan uint64, 16)
	child, cancel := context.WithCancel(ctx)
	defer cancel()
	go func() {
		ticker := time.NewTicker(period)
		defer ticker.Stop()
		for {
			select {
			case <-child.Done():
				return
			case <-ticker.C:
				pic := latest.Load()
				if pic == nil {
					continue
				}
				select {
				case ids <- pic.seq:
				case <-child.Done():
					return
				}
				if _, err := in.Write(pic.jpeg); err != nil {
					return
				}
			}
		}
	}()
	scan := bufio.NewScanner(out)
	scan.Buffer(make([]byte, 128<<10), maxPacket)
	scan.Split(splitUnit)
	var last uint64
	for scan.Scan() {
		var id uint64
		select {
		case id = <-ids:
		case <-ctx.Done():
			return ctx.Err()
		}
		if err := track.WriteSample(media.Sample{Data: scan.Bytes(), Duration: period}); err != nil {
			return err
		}
		if id != last {
			emit(map[string]any{"kind": "frame", "seq": id})
			last = id
		}
	}
	return errors.New("video encoder stopped")
}

func run() error {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	input := bufio.NewReader(os.Stdin)
	init, err := readPacket(input)
	if err != nil {
		return err
	}
	var cfg struct{ Kind, Audio, Video string }
	if json.Unmarshal(init, &cfg) != nil || cfg.Kind != "start" || (cfg.Audio != "" && cfg.Audio != "opus") || (cfg.Video != "" && cfg.Video != "h264") {
		return errors.New("invalid start")
	}
	duplex, direct := cfg.Audio == "opus", cfg.Video == "h264"
	m := &webrtc.MediaEngine{}
	h264 := webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeH264, ClockRate: 90000, SDPFmtpLine: "level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f", RTCPFeedback: []webrtc.RTCPFeedback{{Type: "nack"}, {Type: "nack", Parameter: "pli"}}}
	opus := webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeOpus, ClockRate: 48000, Channels: 2, SDPFmtpLine: "minptime=10;useinbandfec=1"}
	if err = m.RegisterCodec(webrtc.RTPCodecParameters{RTPCodecCapability: h264, PayloadType: 102}, webrtc.RTPCodecTypeVideo); err != nil {
		return err
	}
	if err = m.RegisterCodec(webrtc.RTPCodecParameters{RTPCodecCapability: opus, PayloadType: 111}, webrtc.RTPCodecTypeAudio); err != nil {
		return err
	}
	pc, err := webrtc.NewAPI(webrtc.WithMediaEngine(m)).NewPeerConnection(webrtc.Configuration{})
	if err != nil {
		return err
	}
	defer pc.Close()
	audioIn := make(chan []byte, 5)
	pc.OnTrack(func(track *webrtc.TrackRemote, _ *webrtc.RTPReceiver) {
		if !duplex || track.Kind() != webrtc.RTPCodecTypeAudio {
			return
		}
		go func() {
			for {
				pkt, _, e := track.ReadRTP()
				if e != nil {
					return
				}
				emit(map[string]any{
					"kind":      "audio",
					"codec":     track.Codec().MimeType,
					"timestamp": pkt.Timestamp, "sequence": pkt.SequenceNumber,
					"payload": pkt.Payload,
				})
			}
		}()
	})
	// A single screen track and an Opus track, silent by default. No desktop or audio device.
	video, err := webrtc.NewTrackLocalStaticSample(h264, "video", "rua")
	if err != nil {
		return err
	}
	audio, err := webrtc.NewTrackLocalStaticSample(opus, "audio", "rua")
	if err != nil {
		return err
	}
	for _, track := range []*webrtc.TrackLocalStaticSample{audio, video} {
		dir := webrtc.RTPTransceiverDirectionSendonly
		if track == audio {
			dir = webrtc.RTPTransceiverDirectionSendrecv
		}
		tr, e := pc.AddTransceiverFromTrack(track, webrtc.RTPTransceiverInit{Direction: dir})
		if e != nil {
			return e
		}
		go func() {
			for {
				if _, _, e := tr.Sender().ReadRTCP(); e != nil {
					return
				}
			}
		}()
	}
	ordered, negotiated, id := true, true, uint16(0)
	dc, err := pc.CreateDataChannel("", &webrtc.DataChannelInit{Ordered: &ordered, Negotiated: &negotiated, ID: &id})
	if err != nil {
		return err
	}
	failed := make(chan error, 1)
	fail := func(e error) {
		select {
		case failed <- e:
		default:
		}
	}
	dc.OnMessage(func(msg webrtc.DataChannelMessage) { emit(map[string]any{"kind": "dc_recv", "raw": string(msg.Data)}) })
	dc.OnClose(func() { fail(errors.New("data channel closed")) })
	dc.OnOpen(func() { emit(map[string]string{"kind": "dc_open"}) })
	pc.OnConnectionStateChange(func(st webrtc.PeerConnectionState) {
		emit(map[string]string{"kind": "state", "state": st.String()})
		if st == webrtc.PeerConnectionStateFailed {
			fail(errors.New("peer connection failed"))
		}
	})
	offer, err := pc.CreateOffer(nil)
	if err != nil {
		return err
	}
	ready := webrtc.GatheringCompletePromise(pc)
	if err = pc.SetLocalDescription(offer); err != nil {
		return err
	}
	select {
	case <-ready:
	case <-time.After(6 * time.Second):
		return errors.New("ICE timeout")
	}
	emit(map[string]string{"kind": "offer", "sdp": pc.LocalDescription().SDP})
	answer, err := readPacket(input)
	if err != nil {
		return err
	}
	var reply struct{ SDP string }
	if json.Unmarshal(answer, &reply) != nil || reply.SDP == "" {
		return errors.New("invalid answer")
	}
	if err = pc.SetRemoteDescription(webrtc.SessionDescription{Type: webrtc.SDPTypeAnswer, SDP: reply.SDP}); err != nil {
		return errors.New("answer rejected")
	}
	var latest atomic.Pointer[picture]
	if !direct {
		go func() { fail(encode(ctx, &latest, video)) }()
	}
	go func() {
		tick := time.NewTicker(time.Second)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				if s := pc.SCTP().Stats().SmoothedRoundTripTime; s > 0 {
					emit(map[string]any{"kind": "rtt", "ms": s * 1000})
				}
			}
		}
	}()
	go func() {
		t := time.NewTicker(20 * time.Millisecond)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				// Exactly one RTP interval per tick, even after gaps or bursts.
				data := []byte{0xf8, 0xff, 0xfe}
				select {
				case data = <-audioIn:
				default:
				}
				if e := audio.WriteSample(media.Sample{Data: data, Duration: 20 * time.Millisecond}); e != nil {
					fail(e)
					return
				}
			}
		}
	}()
	go func() {
		var last uint64
		for {
			b, e := readPacket(input)
			if e != nil {
				fail(e)
				return
			}
			if direct && len(b) > 13 && b[0] == 'H' && bytes.HasPrefix(b[9:], []byte{0, 0, 0, 1}) {
				id := binary.BigEndian.Uint64(b[1:9])
				if err := video.WriteSample(media.Sample{Data: b[9:], Duration: period}); err != nil {
					fail(err)
					return
				}
				if id != last {
					emit(map[string]any{"kind": "frame", "seq": id})
					last = id
				}
				continue
			}
			if duplex && len(b) > 1 && len(b) <= 1276 && b[0] == 'A' {
				select {
				case audioIn <- b[1:]:
				default:
					select {
					case <-audioIn:
					default:
					}
					audioIn <- b[1:]
				}
				continue
			}
			if !direct && len(b) > 10 && b[0] == 'V' && b[9] == 255 && b[10] == 216 {
				latest.Store(&picture{binary.BigEndian.Uint64(b[1:9]), b[9:]})
				continue
			}
			var pkt struct {
				Kind  string
				Event json.RawMessage
			}
			if json.Unmarshal(b, &pkt) != nil || pkt.Kind != "dc_send" || len(pkt.Event) == 0 {
				fail(errors.New("control packet invalid"))
				return
			}
			if e = dc.SendText(string(pkt.Event)); e != nil {
				fail(errors.New("event delivery failed"))
				return
			}
		}
	}()
	return <-failed
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "audio-formats" {
		fmt.Println("opus-20ms")
		return
	}
	if len(os.Args) > 1 && os.Args[1] == "video-formats" {
		fmt.Println("jpeg h264")
		return
	}
	if len(os.Args) > 1 && os.Args[1] == "version" {
		fmt.Println("ruad 0.3.0")
		return
	}
	if e := run(); e != nil && !errors.Is(e, io.EOF) {
		emit(map[string]string{"kind": "fatal", "message": e.Error()})
		os.Exit(1)
	}
}
