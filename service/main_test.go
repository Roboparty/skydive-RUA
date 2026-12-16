// SPDX-License-Identifier: GPL-3.0-only
package main

import (
	"bufio"
	"bytes"
	"errors"
	"io"
	"testing"
)

func TestReadPacket(t *testing.T) {
	for _, bad := range [][]byte{{0, 0, 0, 0}, {1, 0, 0, 1}, {0, 0, 0, 2, 'a'}} {
		if _, err := readPacket(bytes.NewReader(bad)); err == nil {
			t.Fatal("malformed size accepted")
		}
	}
	r := bytes.NewReader([]byte{0, 0, 0, 1, 1, 0, 0, 0, 1, 2})
	for i := 1; i < 3; i++ {
		p, e := readPacket(r)
		if e != nil || len(p) != 1 || p[0] != byte(i) {
			t.Fatal("message order")
		}
	}
	if _, e := readPacket(r); !errors.Is(e, io.EOF) {
		t.Fatal("EOF expected")
	}
}

func TestH264Units(t *testing.T) {
	a := []byte{0, 0, 0, 1, 9, 16, 0, 0, 0, 1, 103, 98, 0, 0, 1, 101, 16}
	b := []byte{0, 0, 0, 1, 9, 48, 0, 0, 1, 65, 16}
	s := bufio.NewScanner(bytes.NewReader(append(a, b...)))
	s.Split(splitUnit)
	for _, frame := range [][]byte{a, b} {
		if !s.Scan() || !bytes.Equal(s.Bytes(), frame) {
			t.Fatal("incorrect access unit")
		}
	}
	if s.Scan() || s.Err() != nil {
		t.Fatal("stream not drained")
	}
}
