package main

import (
	"testing"
	"time"
)

func TestLuhn(t *testing.T) {
	// Built with the documented algorithm for YYMMDD SSSS C A Z; not real people.
	for _, id := range []string{"8001015009087", "9202204720083"} {
		if !LuhnValid(id) {
			t.Errorf("%s should be valid", id)
		}
	}
	for _, id := range []string{"8001015009088", "800101500908", "80010150090A7", ""} {
		if LuhnValid(id) {
			t.Errorf("%s should be invalid", id)
		}
	}
}

func TestIDFacts(t *testing.T) {
	today := time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC)
	dob, g, err := IDFacts("8001015009087", today)
	if err != nil || dob.Format("2006-01-02") != "1980-01-01" || g != "M" {
		t.Fatalf("got %v %s %v", dob, g, err)
	}
	if _, _, err := IDFacts("0502294720086", today); err == nil { // 29 Feb 2005 does not exist
		t.Fatal("expected an error for 29 Feb 2005")
	}
	dob, g, _ = IDFacts("9202204720083", today)
	if dob.Format("2006-01-02") != "1992-02-20" || g != "F" {
		t.Fatalf("got %v %s", dob, g)
	}
}

func TestNames(t *testing.T) {
	cases := []struct {
		fa, sa, fb, sb string
		want           bool
	}{
		{"Thando Mpho", "Dlamini", "THANDO MPHO", "DLAMINI", true},
		{"Thando", "Dlamini", "Thando Mpho", "Dlamini", true},
		{"T M", "Dlamini", "Thando Mpho", "Dlamini", true},
		{"Mpho", "Dlamini", "Thando Mpho", "Dlamini", false},
		{"Thando", "Dlamini", "Thando", "Zulu", false},
		{"Anne-Marie", "van der Merwe", "ANNE MARIE", "VAN DER MERWE", true},
		{"LT", "Govender", "Lerato Thandeka", "Govender", true},
		{"LM", "Govender", "Lerato Thandeka", "Govender", false},
	}
	for _, c := range cases {
		if got := NamesMatch(c.fa, c.sa, c.fb, c.sb); got != c.want {
			t.Errorf("NamesMatch(%q %q, %q %q) = %v", c.fa, c.sa, c.fb, c.sb, got)
		}
	}
	if !FullNameMatch("MR T M DLAMINI", "Thando Mpho", "Dlamini") || FullNameMatch("DLAMINI", "Thando", "Dlamini") {
		t.Error("FullNameMatch")
	}
}

func goodCase() Case {
	addr := Address{Line1: "12 Protea Street", Suburb: "Rondebosch", City: "Cape Town", PostalCode: "7700"}
	return Case{
		CaseID: "c1", Today: "2026-12-10",
		Form: Form{FirstNames: "Thando Mpho", Surname: "Dlamini", IDNumber: "8001015009087", DateOfBirth: "1980-01-01",
			Gender: "M", Address: addr, Bank: Bank{Bank: "Umoya Bank", BranchCode: "470100", AccountNumber: "1234567890"}},
		Documents: Documents{
			IDDocument:     IDDocument{Present: true, FirstNames: "THANDO MPHO", Surname: "DLAMINI", IDNumber: "800101 5009 087", MinConfidence: 97},
			ProofOfAddress: ProofOfAddress{Present: true, Name: "MR T M DLAMINI", Address: Address{Line1: "12 PROTEA STREET", PostalCode: "7700"}, IssueDate: "2026-11-15", MinConfidence: 95},
			BankLetter:     BankLetter{Present: true, AccountHolder: "Thando Mpho Dlamini", Bank: "UMOYA BANK", BranchCode: "470100", AccountNumber: "1234 567 890", MinConfidence: 96},
		},
	}
}

func TestApproveAndEachDefect(t *testing.T) {
	if r := Validate(goodCase()); r.Decision != "approve" {
		t.Fatalf("clean case referred: %v", r.Reasons)
	}
	defects := map[string]func(*Case){
		"id_checksum":                   func(c *Case) { c.Form.IDNumber = "8001015009088"; c.Documents.IDDocument.IDNumber = "8001015009088" },
		"dob_matches_id":                func(c *Case) { c.Form.DateOfBirth = "1980-01-02" },
		"gender_matches_id":             func(c *Case) { c.Form.Gender = "F" },
		"proof_of_address_recent":       func(c *Case) { c.Documents.ProofOfAddress.IssueDate = "2026-08-01" },
		"address_matches_form":          func(c *Case) { c.Documents.ProofOfAddress.Address.Line1 = "14 Protea Street" },
		"account_holder_matches":        func(c *Case) { c.Documents.BankLetter.AccountHolder = "Sipho Dlamini" },
		"bank_details_match_form":       func(c *Case) { c.Documents.BankLetter.AccountNumber = "1234567891" },
		"branch_code_known":             func(c *Case) { c.Documents.BankLetter.BranchCode = "999999"; c.Form.Bank.BranchCode = "999999" },
		"documents_present":             func(c *Case) { c.Documents.BankLetter.Present = false },
		"id_document_readable":          func(c *Case) { c.Documents.IDDocument.MinConfidence = 40 },
		"name_matches_id_document":      func(c *Case) { c.Documents.IDDocument.Surname = "DLAMINI-NKOSI" },
		"proof_of_address_name_matches": func(c *Case) { c.Documents.ProofOfAddress.Name = "B KHUMALO" },
		"id_number_matches_document":    func(c *Case) { c.Documents.IDDocument.IDNumber = "9202204720083" },
	}
	for want, breakIt := range defects {
		c := goodCase()
		breakIt(&c)
		r := Validate(c)
		found := false
		for _, x := range r.Reasons {
			found = found || x == want
		}
		if r.Decision != "refer" || !found {
			t.Errorf("defect %s: decision %s, reasons %v", want, r.Decision, r.Reasons)
		}
	}
}
