CXX ?= clang++
CXXFLAGS ?= -std=c++20 -O2 -Wall -Wextra -Wno-unused-parameter -ffp-contract=off -fno-fast-math
UNAME := $(shell uname -s)
LDLIBS ?= $(if $(filter Darwin,$(UNAME)),-framework Accelerate,-llapack -lblas)
BUILD ?= build
SRC := $(wildcard src/*.cpp)
OBJ := $(SRC:src/%.cpp=$(BUILD)/%.o)
BIN := $(BUILD)/topcc

all: $(BIN)

$(BUILD)/%.o: src/%.cpp $(wildcard src/*.hpp)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BIN): $(OBJ)
	$(CXX) $(CXXFLAGS) $(OBJ) $(LDLIBS) -o $@

clean:
	rm -rf $(BUILD)

.PHONY: all clean
