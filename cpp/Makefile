CXX ?= clang++
CXXFLAGS ?= -std=c++20 -O2 -Wall -Wextra -Wno-unused-parameter -ffp-contract=off -fno-fast-math
UNAME := $(shell uname -s)
LDLIBS ?= $(if $(filter Darwin,$(UNAME)),-framework Accelerate,-llapack -lblas)
BUILD ?= build
SRC := $(wildcard src/*.cpp)
OBJ := $(SRC:src/%.cpp=$(BUILD)/%.o)
BIN := $(BUILD)/topcc
CC_SRC := $(wildcard src/top_cc/*.cpp)
CC_OBJ := $(CC_SRC:src/top_cc/%.cpp=$(BUILD)/top_cc/%.o)
COMMON_OBJ := $(filter-out $(BUILD)/main.o,$(OBJ))
CC_BIN := $(BUILD)/top_cc

all: $(BIN) $(CC_BIN)

$(BUILD)/%.o: src/%.cpp $(wildcard src/*.hpp)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BIN): $(OBJ)
	$(CXX) $(CXXFLAGS) $(OBJ) $(LDLIBS) -o $@

$(BUILD)/top_cc/%.o: src/top_cc/%.cpp $(wildcard src/*.hpp) $(wildcard src/top_cc/*.hpp)
	@mkdir -p $(BUILD)/top_cc
	$(CXX) $(CXXFLAGS) -Isrc -c $< -o $@

$(CC_BIN): $(CC_OBJ) $(COMMON_OBJ)
	$(CXX) $(CXXFLAGS) $(CC_OBJ) $(COMMON_OBJ) $(LDLIBS) -o $@

clean:
	rm -rf $(BUILD)

.PHONY: all clean
