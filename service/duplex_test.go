// SPDX-License-Identifier: GPL-3.0-only
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"os"
	"os/exec"
	"testing"
	"time"

	"github.com/pion/webrtc/v4"
	"github.com/pion/webrtc/v4/pkg/media"
)

// Exercise the real worker pipes, negotiated data channel and both RTP directions.
func TestDuplex(t *testing.T) {
	if os.Getenv("RUA_TEST_WORKER") == "1" {
		if run() != nil {
			os.Exit(1)
		}
		os.Exit(0)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(ctx, exe, "-test.run=^TestDuplex$")
	cmd.Env = append(os.Environ(), "RUA_TEST_WORKER=1")
	in, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() { cancel(); in.Close(); _ = cmd.Wait() }()
	send := func(data []byte) {
		if err := binary.Write(in, binary.BigEndian, uint32(len(data))); err != nil {
			t.Fatal(err)
		}
		if _, err := in.Write(data); err != nil {
			t.Fatal(err)
		}
	}
	send([]byte(`{"kind":"start","video":"h264","audio":"opus"}`))
	r := bufio.NewScanner(out)
	if !r.Scan() {
		t.Fatal("no offer")
	}
	var offer struct{ SDP string }
	if err = json.Unmarshal(r.Bytes(), &offer); err != nil {
		t.Fatal(err)
	}
	pc, err := webrtc.NewPeerConnection(webrtc.Configuration{})
	if err != nil {
		t.Fatal(err)
	}
	defer pc.Close()
	id, yes := uint16(0), true
	dc, err := pc.CreateDataChannel("", &webrtc.DataChannelInit{Negotiated: &yes, Ordered: &yes, ID: &id})
	if err != nil {
		t.Fatal(err)
	}
	audio, err := webrtc.NewTrackLocalStaticSample(webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeOpus, ClockRate: 48000, Channels: 2}, "audio", "test")
	if err != nil {
		t.Fatal(err)
	}
	if _, err = pc.AddTrack(audio); err != nil {
		t.Fatal(err)
	}
	marks := make(chan string, 128)
	mark := func(s string) {
		select {
		case marks <- s:
		case <-ctx.Done():
		}
	}
	up, down := []byte{0xf8, 0xff, 0xfd}, []byte{0xf8, 0xff, 0xfc}
	dc.OnMessage(func(m webrtc.DataChannelMessage) {
		if string(m.Data) == `{"type":"ack"}` {
			mark("ack")
		}
	})
	pc.OnTrack(func(track *webrtc.TrackRemote, _ *webrtc.RTPReceiver) {
		for {
			p, _, err := track.ReadRTP()
			if err != nil {
				return
			}
			if track.Kind() == webrtc.RTPCodecTypeVideo {
				mark("video")
				return
			}
			if bytes.Equal(p.Payload, up) {
				mark("up")
				return
			}
		}
	})
	if err = pc.SetRemoteDescription(webrtc.SessionDescription{Type: webrtc.SDPTypeOffer, SDP: offer.SDP}); err != nil {
		t.Fatal(err)
	}
	answer, err := pc.CreateAnswer(nil)
	if err != nil {
		t.Fatal(err)
	}
	ready := webrtc.GatheringCompletePromise(pc)
	if err = pc.SetLocalDescription(answer); err != nil {
		t.Fatal(err)
	}
	select {
	case <-ready:
	case <-ctx.Done():
		t.Fatal("ICE")
	}
	data, _ := json.Marshal(pc.LocalDescription())
	send(data)
	go func() {
		for r.Scan() {
			var v struct {
				Kind, Raw string
				Payload   []byte
			}
			if json.Unmarshal(r.Bytes(), &v) != nil {
				continue
			}
			if v.Kind == "dc_open" {
				mark("open")
			}
			if v.Kind == "dc_recv" && v.Raw == `{"type":"stop"}` {
				mark("stop")
			}
			if v.Kind == "audio" && bytes.Equal(v.Payload, down) {
				mark("down")
			}
			if v.Kind == "fatal" {
				mark("fatal")
			}
		}
	}()
	tick := time.NewTicker(20 * time.Millisecond)
	defer tick.Stop()
	seen := map[string]bool{}
	for len(seen) < 6 {
		select {
		case <-ctx.Done():
			t.Fatalf("missing media or control events: %v", seen)
		case event := <-marks:
			if event == "fatal" {
				t.Fatal("worker failed")
			}
			seen[event] = true
		case <-tick.C:
			if !seen["open"] {
				continue
			}
			send(append([]byte{'A'}, up...))
			send([]byte{'H', 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0x65, 0x88, 0x84})
			send([]byte(`{"kind":"dc_send","event":{"type":"ack"}}`))
			if err = audio.WriteSample(media.Sample{Data: down, Duration: 20 * time.Millisecond}); err != nil {
				t.Fatal(err)
			}
			if err = dc.SendText(`{"type":"stop"}`); err != nil {
				t.Fatal(err)
			}
		}
	}
	t.Log(seen)
}
