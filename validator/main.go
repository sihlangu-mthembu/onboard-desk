package main

// A Lambda function on the provided.al2023 runtime, written against the Lambda Runtime API with the standard
// library only: fetch the next event, validate it, post the result. Run with no Lambda around it
// (AWS_LAMBDA_RUNTIME_API unset), it reads one case from stdin and prints the result, for local use and tests.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
)

func handle(body []byte) ([]byte, error) {
	var c Case
	if err := json.Unmarshal(body, &c); err != nil {
		return nil, fmt.Errorf("bad case JSON: %w", err)
	}
	return json.Marshal(Validate(c))
}

func main() {
	api := os.Getenv("AWS_LAMBDA_RUNTIME_API")
	if api == "" {
		in, _ := io.ReadAll(os.Stdin)
		out, err := handle(in)
		if err != nil {
			log.Fatal(err)
		}
		os.Stdout.Write(append(out, '\n'))
		return
	}
	base := "http://" + api + "/2018-06-01/runtime/invocation/"
	for {
		resp, err := http.Get(base + "next")
		if err != nil {
			log.Fatal(err)
		}
		reqID := resp.Header.Get("Lambda-Runtime-Aws-Request-Id")
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		out, err := handle(body)
		if err != nil {
			msg, _ := json.Marshal(map[string]string{"errorMessage": err.Error(), "errorType": "InvalidCase"})
			http.Post(base+reqID+"/error", "application/json", bytes.NewReader(msg))
			continue
		}
		http.Post(base+reqID+"/response", "application/json", bytes.NewReader(out))
	}
}
